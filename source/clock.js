(function () {
"use strict";
var $ = function (id) { return document.getElementById(id); };
var audio = $("quiet"), panel = $("panel"), started = false, wantLoop = true, hasFailed = false;
var wasPlaying = false, toastTimer, closeTimer, lastMinute = "", clockFmt, dateFmt, shortFmt, today="";
// The browser time zone applies until the Pi sends its settings.
var cfg = {place:"",night_start:22,night_end:7};
var model = null, received = 0, offline = false, counter = 0, lastState = "";
function stored(key, fallback) { try {return localStorage.getItem("clock."+key) || fallback;} catch(e) {return fallback;} }
function save(key, v) { try {localStorage.setItem("clock."+key,v);} catch(e) {} }
var mode = stored("mode","auto"), h24 = stored("hours","12") === "24";
wantLoop = stored("loop","yes") === "yes";
var levels=[10,15,20,25,30,40,50,60,70,80,90,100], level=levels.indexOf(Number(stored("night","40"))), adjusting=false, adjustTimer;
if(level<0) level=levels.indexOf(40);
// Choices on the More page stay in this browser. The Pi supplies the defaults.
var extras=["forecast","alerts","lightning","gusts","moon"], winds={mph:"mph",kmh:"km/h",ms:"m/s",kt:"kt"};
function forget(key) { try {localStorage.removeItem("clock."+key);} catch(e) {} }
function pick(key, allowed, fallback) { var v=stored(key,""); return allowed.indexOf(v)>=0?v:fallback; }
function units() { return pick("units",["us","metric"],cfg.units==="metric"?"metric":"us"); }
function windUnit() {
  var theirs=cfg.wind_unit || "mph", usual={us:"mph",metric:"km/h"};
  // Follow a changed unit system unless a wind unit was chosen here or on the Pi.
  return pick("wind",["mph","km/h","m/s","kt"],theirs===usual[cfg.units]?usual[units()]:theirs);
}
function nightHour(key) {
  var v=stored(key,""), n=Number(v);
  return v!=="" && n>=0 && n<=23 && n%1===0 ? n : (key==="from"?cfg.night_start:cfg.night_end);
}
function nightColor() { return pick("color",["amber","red","white"],"amber"); }
function offered(key) { return !!(model && model.features && model.features[key]); }
function shown(key) { return offered(key) && stored("show."+key,"yes")==="yes"; }
function resize() { $("face").style.fontSize = Math.min(window.innerHeight / 100, window.innerWidth / 200) + "px"; }
function notify(message) {
  clearTimeout(toastTimer); $("message").textContent = message; $("message").hidden = false;
  toastTimer = setTimeout(function () { $("message").hidden = true; }, 3500);
}
function formatters() {
  try {
    clockFmt = new Intl.DateTimeFormat("en-GB",{timeZone:cfg.time_zone,hour:"2-digit",minute:"2-digit",hour12:false});
    dateFmt = new Intl.DateTimeFormat("en-US",{timeZone:cfg.time_zone,weekday:"long",month:"long",day:"numeric"});
    shortFmt = new Intl.DateTimeFormat("en-US",{timeZone:cfg.time_zone,weekday:"short",month:"short",day:"numeric"});
  } catch(e) { clockFmt = dateFmt = shortFmt = null; }
  lastMinute = "";
}
var warningSign='<svg viewBox="0 0 32 32" aria-hidden="true"><path d="M16 4 30 28H2ZM16 13v7m0 4v.1"/></svg>';
var alertShown=false;
function currentAlert() {
  var a=model && model.alert;
  return a && shown("alerts") && (Date.now()-received)/1000<a.ttl ? a : null;
}
function hourText(t, withDay) {
  // "6 PM", "6:45 PM" or "18:45". Times 18 hours away or more also name the day.
  var d=new Date(t*1000), far=withDay && Math.abs(d-Date.now())>=64800e3;
  try {
    var text=new Intl.DateTimeFormat(h24?"en-GB":"en-US",{timeZone:cfg.time_zone,hour:h24?"2-digit":"numeric",minute:"2-digit",hour12:!h24}).format(d);
    if(!h24) text=text.replace(":00","").replace(/\s+/g," ");
    else text=text.replace(/^24/,"00");
    return (far?new Intl.DateTimeFormat("en-US",{timeZone:cfg.time_zone,weekday:"short"}).format(d)+" ":"")+text;
  } catch(e) { return ""; }
}
function alertText(a) {
  var t=a.onset*1000>Date.now()+60000?" from "+hourText(a.onset,true):(a.ends?" until "+hourText(a.ends,true):"");
  return a.event+t;
}
function showTop() {
  // An alert takes the top line. The date moves to the footer.
  var a=currentAlert(), top=$("date");
  alertShown=!!a;
  top.classList.toggle("alert",alertShown);
  if(a) { top.innerHTML=warningSign; top.appendChild(document.createTextNode(alertText(a))); }
  else top.textContent=today;
  $("alertCredit").hidden=!a;
  $("alertInfo").hidden=!(a && a.others.length);
  $("alertInfo").textContent=a && a.others.length?"Also in effect or coming: "+a.others.join(", "):"";
}
// Each figure is a single centerline, so width and spacing stay consistent across Silk fonts.
var figures = [
 "M55 12 C26 12 12 32 12 69 V101 C12 138 26 158 55 158 S98 138 98 101 V69 C98 32 84 12 55 12Z",
 "M23 43 L62 13 V157",
 "M13 52 C15 26 31 12 56 12 C81 12 96 26 96 48 C96 66 87 78 69 94 L12 148 V156 H100",
 "M14 42 C19 21 35 12 55 12 C80 12 95 26 95 47 C95 68 78 82 55 82 H46 H55 C84 82 99 96 99 119 C99 144 80 158 54 158 C32 158 15 147 10 126",
 "M79 157 V13 H73 L9 111 V116 H103",
 "M94 14 H24 L16 81 C25 73 39 67 55 67 C83 67 99 85 99 111 C99 139 81 158 53 158 C32 158 16 147 10 129",
 "M93 36 C86 20 74 12 55 12 C25 12 12 38 12 84 V106 C12 139 30 158 56 158 C81 158 99 139 99 112 C99 86 81 68 56 68 C31 68 12 87 12 109",
 "M8 14 H101 L38 157",
 "M55 82 C31 82 16 68 16 47 C16 26 32 12 55 12 C78 12 94 26 94 47 C94 68 79 82 55 82 C28 82 10 97 10 120 C10 143 29 158 55 158 C81 158 100 143 100 120 C100 97 82 82 55 82Z",
 "M17 134 C24 150 36 158 55 158 C85 158 98 132 98 86 V64 C98 31 80 12 54 12 C29 12 11 31 11 58 C11 84 29 102 54 102 C79 102 98 83 98 61"
];
function draw(digits, suffix) {
  var x=0, output="";
  for (var i=0; i<digits.length; i++) {
    var ch=digits[i];
    if (ch === ":") {
      output += '<g fill="var(--amber)"><circle cx="'+(x+14)+'" cy="56" r="11"/><circle cx="'+(x+14)+'" cy="117" r="11"/></g>';
      x+=44;
    } else {
      var firstOne = i===0 && ch==="1";
      output += '<path transform="translate('+(x-(firstOne?13:0))+' 0)" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="19" d="'+figures[Number(ch)]+'"/>';
      x+=firstOne?81:124;
    }
  }
  x-=14;
  if (suffix) {
    output += '<text x="'+(x+14)+'" y="163" font-size="30" letter-spacing=".3" font-weight="500" fill="var(--amber)">'+suffix+'</text>';
    x+=65;
  }
  $("time").setAttribute("viewBox","0 0 "+x+" 170");
  $("time").innerHTML=output;
  $("clock").setAttribute("aria-label",digits+" "+suffix+". Clock settings");
}
function tick() {
  var d=new Date(), h=d.getHours(), m=d.getMinutes(), date="";
  if (clockFmt) {
    var hm=clockFmt.format(d).match(/[0-9]+/g);
    if (hm && hm.length>=2) { h=Number(hm[0])%24; m=Number(hm[1]); }
    date=dateFmt.format(d);
  } else { date=d.toDateString(); }
  var key=date+"/"+h+"/"+m;
  if (key !== lastMinute) {
    var a=nightHour("from"),b=nightHour("to");
    var night=a>b ? (h>=a || h<b) : (h>=a && h<b);
    document.body.classList.toggle("night", adjusting || mode==="night" || (mode==="auto" && night));
    today=date; showTop();
    draw((h24?("0"+h).slice(-2):String(h%12||12))+":"+("0"+m).slice(-2), h24?"":(h>=12?"PM":"AM"));
    lastMinute=key;
  }
  if(alertShown && !currentAlert()) renderWeather();
  if(model && model.weather) {
    var elapsed=(Date.now()-received)/1000;
    var state=(elapsed>=model.weather.ttl?"old":"ok")+(elapsed>=model.weather.model_ttl?"old":"ok");
    if(model.station && model.observation_age_s+elapsed>120) state+="oldRate";
    if(model.lightning && elapsed>=model.lightning.ttl) state+="clear";
    if(state!==lastState) {lastState=state; renderWeather();}
  }
}
var sun='<circle cx="32" cy="32" r="14"/><path d="M32 3v8m0 42v8M3 32h8m42 0h8M12 12l5 5m30 30 5 5M12 52l5-5m30-30 5-5"/>';
var moon='<path d="M50 45A25 25 0 0 1 23 7a25 25 0 1 0 27 38Z"/><path d="M44 8v12m-6-6h12M54 24v6m-3-3h6"/>';
function moonIcon() {
  // The lit part of the moon as seen from this half of the world.
  var info=model && model.moon;
  if(!info || !shown("moon")) return moon;
  var p=info.phase, wane=p>0.5, q=wane?1-p:p, x=Math.cos(2*Math.PI*q), lit="";
  if(q>=0.02) lit='<path fill="currentColor" stroke="none" d="M32 10A22 22 0 0 1 32 54A'+(Math.abs(x)*22).toFixed(2)+' 22 0 0 '+(x>0?0:1)+' 32 10Z"'+(wane!==info.south?' transform="translate(64 0) scale(-1 1)"':'')+'/>';
  return '<circle cx="32" cy="32" r="22" stroke-width="2" opacity=".5"/>'+lit;
}
var cloud='<path stroke="var(--cool)" fill="#000" d="M18 48a12 12 0 1 1 2-24 17 17 0 0 1 33 4 10 10 0 0 1-3 20Z"/>';
var bolt='<path d="M37 34L26 48h12l-9 13"/>';
var drops='<path stroke="var(--cool)" d="M22 55l-2 5m14-5-2 5m14-5-2 5"/>';
var thermometer='<path d="M22 37V14a8 8 0 1 1 16 0v23a13 13 0 1 1-16 0Z M30 22v26m16-33h8m-8 10h5"/><circle cx="30" cy="47" r="5" fill="currentColor"/>';
function rainName(w) { return w.rain_level?w.rain_level+" rain":"Rain"; }
// Open-Meteo's own levels, used when no station is reporting rain.
var wetCodes={51:"Light drizzle",53:"Drizzle",55:"Heavy drizzle",56:"Freezing drizzle",57:"Freezing drizzle",61:"Light rain",63:"Moderate rain",65:"Heavy rain",66:"Freezing rain",67:"Freezing rain",80:"Light showers",81:"Showers",82:"Heavy showers"};
function condition(w, regional) {
  if (w.hail) return ["Hail",cloud+drops];
  if (w.rain) return [rainName(w),cloud+drops];
  var c=w.code;
  if(!regional || c==null) return [w.humidity==null?"Outside":Math.round(w.humidity)+"% humidity",thermometer];
  if(c<=1) return [w.day?"Sunny":"Clear",w.day?sun:moonIcon()];
  if(c===2) return ["Partly cloudy",'<g transform="translate(0 -1) scale(.68)">'+(w.day?sun:moonIcon())+'</g><g transform="translate(4 12) scale(.92)">'+cloud+'</g>'];
  if(c===3) return ["Overcast",cloud];
  if(c<=48) return ["Fog",'<path stroke="var(--cool)" d="M6 20h42M15 32h43M6 44h42"/>'];
  if(wetCodes[c]) return [wetCodes[c],cloud+drops];
  if(c<=57) return ["Drizzle",cloud+drops];
  if((c>=71 && c<=77)||c===85||c===86) return ["Snow",cloud+'<path d="M23 57h.1M35 57h.1M47 57h.1"/>'];
  if(c>=95) return ["Thunderstorms",cloud+bolt];
  return [c>=80?"Showers":"Rain",cloud+drops];
}
// The Pi reports degrees F, mph and inches. Convert only for display.
function metric() { return units()==="metric"; }
function degrees(f) { return Math.round(metric()?(f-32)/1.8:f)+0; }
function windSpeed(mph) {
  var unit=windUnit(), factor={"km/h":1.609344,"m/s":0.44704,"kt":0.868976}[unit] || 1;
  return Math.round(mph*factor)+" "+unit;
}
function rainAmount(n) {
  if(metric()) { n*=25.4; return (n>0 && n<0.05 ? "<0.1" : n.toFixed(1))+" mm"; }
  return (n>0 && n<0.005 ? "<0.01" : n.toFixed(2))+" in";
}
function gustText(w) {
  // Mention gusts only when they stand out from the steady wind.
  if(!shown("gusts") || w.gust==null || w.gust-w.wind<5) return "";
  return ", gusts "+windSpeed(w.gust).split(" ")[0];
}
function lightningText(km) {
  if(km==null) return "Lightning nearby";
  var n=Math.round(metric()?km:km*0.621371);
  return "Lightning "+(n<1?"<1":n)+(metric()?" km":" mi");
}
function since(t) {
  var date=new Date(t*1000);
  try {
    var str=new Intl.DateTimeFormat("en-US",{timeZone:cfg.time_zone,hour:"numeric",minute:"2-digit",hour12:!h24}).format(date);
    if (/^(12:00\s*AM|00:00|24:00)$/i.test(str)) return "today";
    return "since "+str;
  } catch(e) {return "since "+date.toLocaleTimeString();}
}
function striking(age) { return !!(shown("lightning") && model.lightning && age<model.lightning.ttl); }
function showRain(w,valid,age) {
  var one="",two="",note="",f=valid && shown("forecast") && model.forecast,dry=true;
  // A few missed reports rarely change the total, so only a larger gap gets an asterisk.
  var missing=(w && w.rain_missing_minutes) || 0, partial=missing>5;
  if(valid && model.station) {
    dry=!w.rain && !w.hail && !w.rain_recent;
    if(w.rain_rate_in_hr!=null && model.observation_age_s+age<=120) {
      one=rainAmount(w.rain_rate_in_hr)+"/hr";
      // Lightning takes the conditions spot, so name the rain here instead.
      if(w.rain && striking(age)) one=rainName(w)+" "+one;
    } else {
      one="Rain rate unavailable";
    }
    if(w.rain_observed_in!=null) {
      two=rainAmount(w.rain_observed_in)+" "+since(w.rain_since)+(partial?"*":"");
    }
    if(missing) note=(partial?"* ":"")+"Total is missing "+missing+" min of reports.";
    else note="Rate from last minute. "+(w.rain_hour_in!=null?rainAmount(w.rain_hour_in)+" over the last hour.":"Total from received reports.");
  } else if(valid && w.rain_estimate_in!=null && w.rain_interval_seconds) {
    dry=!w.rain_estimate_in;
    one="Est. rain";
    two=rainAmount(w.rain_estimate_in)+" / "+Math.round(w.rain_interval_seconds/60)+" min";
    note="Rain is an Open-Meteo estimate for the last reporting interval.";
  }
  var forecast=!!(f && dry);
  if(forecast) {
    // The rain total moves to the settings panel while the forecast has the line.
    note=(model.station && two?"Rain "+two+(missing?", missing "+missing+" min":"")+". ":"")+"Forecast by Open-Meteo.";
    one=f.label+" "+(f.high==null?"":degrees(f.high)+"° / ")+degrees(f.low)+"°";
    two=f.freezing?(f.rain_chance==null?"Freezing overnight":"Freezing, rain "+Math.round(f.rain_chance)+"%"):(f.rain_chance==null?"":"Rain "+Math.round(f.rain_chance)+"%"+(f.rain_at && f.rain_at*1000>Date.now()?" around "+hourText(f.rain_at):""));
  }
  $("face").classList.toggle("forecast",forecast);
  $("rain").hidden=!one;
  $("face").classList.toggle("hasRain",!!one);
  $("rate").textContent=one;
  $("accum").hidden=!two;
  $("accum").textContent=two;
  $("rainInfo").textContent=note;
  return forecast;
}
function renderWeather() {
  var w=model && model.weather, age=(Date.now()-received)/1000;
  var valid=w && age<w.ttl, regional=valid && model.regional && age<w.model_ttl;
  $("weather").hidden=!valid; $("waiting").hidden=!!valid;

  var station=valid && model.station;
  var localDry=station && w.rain_mm===0 && w.precip_type===0;
  var sky=regional && (!station || (!w.rain && !w.hail && !(localDry && w.code>=51)));
  var forecast=showRain(w,valid,age);
  $("credit").hidden=$("license").hidden=!sky && !forecast;
  $("credit").textContent=!station?"Open-Meteo":(sky?(forecast?"Sky and forecast":"Sky"):"Forecast")+" by Open-Meteo";
  showTop();
  $("location").textContent=(alertShown && shortFmt?shortFmt.format(new Date())+"  ·  ":"")+cfg.place+(station?(model.udp_port===50223?"  ·  Tempest via Node-RED":"  ·  Tempest UDP"):"")+(offline?"  ·  Pi offline":"");
  if(!valid) {
    $("waiting").textContent=(!offline && model && model.regional_status==="Contacting Open-Meteo")?"Checking weather…":"Weather unavailable";
  } else {
    var wx=condition(w,sky), strike=striking(age);
    if(strike) wx=[lightningText(model.lightning.nearest_km),cloud+bolt];
    $("condition").classList.toggle("alert",!!strike);
    $("temperature").innerHTML=degrees(w.temp)+'°<small>'+(metric()?'C':'F')+'</small>';
    $("condition").textContent=wx[0]; $("icon").innerHTML=wx[1];
    $("wind").hidden=w.wind==null; $("speed").textContent=w.wind==null?"":windSpeed(w.wind)+gustText(w);
  }
  var info="Waiting for the Pi";
  if(model) {
    var path=model.udp_port===50223?"Node-RED relay 50223":"UDP 50222";
    if(station) info=model.active_sensor+" · "+path+" · "+Math.max(0,Math.round(model.observation_age_s+age))+"s old";
    else info=(model.udp_status==="Disabled"?"Tempest off":path+" · "+(model.udp_issue || model.udp_status))+(regional?" · Open-Meteo":"");
  }
  if(model && model.sensors && model.udp_status!=="Disabled") {
    var other = Object.keys(model.sensors).filter(function(id) {
      var s=model.sensors[id];
      return !s.selected && s.last_observation_age_s!=null && s.last_observation_age_s+age<300;
    });
    if(!station && other.length && !model.udp_issue) info="Waiting for "+model.target_sensor+" · "+(regional?"Open-Meteo":"No local data");
    $("sensorInfo").textContent=other.length ? "Ignoring "+model.sensors[other[0]].name+" "+other[0] : "";
    $("sensorInfo").hidden=!other.length;
  }
  $("weatherInfo").textContent=offline?"Pi offline. Retrying automatically.":info;
}
function refresh() {
  var seq=++counter, req=new XMLHttpRequest();
  req.open("GET","/status",true); req.timeout=8000;
  function fail(){ if(seq===counter) { offline=true; renderWeather(); } }
  req.onload=function() {
    if(seq!==counter) return;
    try {
      if(req.status!==200) return fail();
      var data=JSON.parse(req.responseText);
      if(!data.time_zone || !data.version) return fail();
      if(data.time_zone!==cfg.time_zone || cfg.night_start!==data.night_start || cfg.night_end!==data.night_end) {
        cfg=data; formatters(); tick();
      }
      cfg=data; model=data; received=Date.now(); offline=false; lastState="";
      renderWeather(); if(!panel.hidden) syncMore();
    } catch(e) { fail(); }
  };
  req.onerror=req.ontimeout=fail;
  req.send();
}
function pressed(id,v) { $(id).setAttribute("aria-pressed",v?"true":"false"); }
// Alexa speech, timers and doorbells can pause the silent loop. Wait before restarting so
// the loop does not compete with them, but act well before the Show returns to its home screen.
var FIRST_RETRY=30000, NEXT_RETRY=60000, RETURN_RETRY=5000, STALL=15000, RENEW=120000;
var retryAt=0, waiting=false, renewAt=0, lastSpot=-1, movedAt=0, quietSound=null, quietUrl="";
function clockMs() { return window.performance && performance.now?performance.now():Date.now(); }
function wanted() { return started && wantLoop && !document.hidden; }
function note(key) { save(key,String(Math.round(Date.now()/1000))); }
function history() {
  var stop=Number(stored("stopped","")), left=Number(stored("left","")), parts=[];
  if(stop>0) parts.push("Last stopped "+hourText(stop,true));
  if(left>0) parts.push((parts.length?"left":"Left")+" the screen "+hourText(left,true));
  return parts.length?". "+parts.join(", ")+".":"";
}
function renew() {
  // A fresh copy of the sound counts as new activity. It comes from memory, so the Pi can be offline.
  if(quietSound) {
    var old=quietUrl;
    quietUrl=URL.createObjectURL(quietSound);
    audio.src=quietUrl;
    if(old) URL.revokeObjectURL(old);
  } else audio.load();
}
function fetchQuiet() {
  var req=new XMLHttpRequest();
  req.open("GET","/silence.mp3",true); req.responseType="arraybuffer";
  req.onload=function(){ if(req.status===200 && req.response) quietSound=new Blob([req.response],{type:"audio/mpeg"}); };
  req.send();
}
function watchLoop() {
  var now=clockMs();
  if(!wanted()) { lastSpot=-1; return; }
  if(audio.paused || audio.ended || audio.error) {
    lastSpot=-1;
    if(!retryAt) retryAt=now+FIRST_RETRY;
    if(now>=retryAt) { retryAt=now+NEXT_RETRY; play(true); }
    return;
  }
  if(audio.currentTime!==lastSpot) { lastSpot=audio.currentTime; movedAt=now; }
  else if(now-movedAt>=STALL) { note("stopped"); movedAt=now; renew(); play(true); return; }
  if(now>=renewAt && quietSound) { renewAt=now+RENEW; renew(); play(true); }
}
function mediaStatus() {
  var active=!audio.paused && !audio.ended && wasPlaying;
  $("start").hidden=started && (!wantLoop || active || waiting || (!hasFailed && !audio.paused));
  $("start").innerHTML='<span aria-hidden="true">▶︎</span> '+(started?"Resume clock":"Start clock");
  $("mediaInfo").textContent=!wantLoop?"Silent loop off. Silk may close when idle.":(active?"Silent loop playing":(hasFailed?"Loop unavailable. Tap Resume clock":(waiting?"Silent loop paused. It will restart":"Silent loop paused")))+(started?history():"");
  $("loop").textContent=wantLoop?"Loop on":"Loop off"; pressed("loop",wantLoop);
  $("full").textContent=document.fullscreenElement || document.webkitFullscreenElement?"Exit full screen":"Full screen";
}
function playbackFailed(err) {
  // Replacing the sound cancels the earlier request. That is not a failure.
  if(err && err.name==="AbortError") return;
  hasFailed=true; waiting=false; wasPlaying=false; mediaStatus();
}
function play(again) {
  if (!wantLoop) return mediaStatus();
  // An automatic retry keeps the Resume button as it is until the sound really plays.
  if(!again) hasFailed=false;
  try {
    if(audio.error) renew();
    var p=audio.play();
    if(p && p.catch) p.catch(playbackFailed);
  } catch(e) { playbackFailed(); }
  mediaStatus();
}
audio.addEventListener("playing",function(){
  wasPlaying=true; hasFailed=waiting=false; retryAt=0;
  if(!renewAt) renewAt=clockMs()+RENEW;
  mediaStatus();
});
audio.addEventListener("pause",function(){
  if(wasPlaying && wanted()) { note("stopped"); waiting=true; retryAt=clockMs()+FIRST_RETRY; }
  wasPlaying=false; mediaStatus();
});
audio.addEventListener("error",function(){playbackFailed();});
function fullscreen(exit) {
  var root=document.documentElement;
  var show=root.requestFullscreen || root.webkitRequestFullscreen;
  var hide=document.exitFullscreen || document.webkitExitFullscreen;
  var inFull=document.fullscreenElement || document.webkitFullscreenElement;
  function failed(){notify("Full screen is unavailable in this browser.");}
  try {
    if(inFull && !exit) return;
    if(!inFull && !show) return failed();
    var p=inFull?hide.call(document):show.call(root);
    if(p && p.catch) p.catch(failed);
  } catch(e) {failed();}
}
function begin(){started=true; play(); fullscreen(false); tick();}
function sync() {
  ["auto","day","night"].forEach(function(k){pressed(k,k===mode);});
  pressed("twentyfour",h24); pressed("twelve",!h24);
  $("schedule").textContent=nightHour("from")===nightHour("to")?"Auto dimming is off. ":"Auto dims "+hourName(nightHour("from"))+" to "+hourName(nightHour("to"))+". ";
  mediaStatus(); syncMore(); lastMinute=""; tick(); if(model) renderWeather();
}
function hourName(h) { return h24?("0"+h).slice(-2)+":00":(h%12||12)+(h>=12?" PM":" AM"); }
function syncMore() {
  var c=nightColor(), u=units(), w=windUnit(), gray=false;
  $("from").textContent=hourName(nightHour("from")); $("to").textContent=hourName(nightHour("to"));
  ["amber","red","white"].forEach(function(k){pressed(k,k===c);document.body.classList.toggle(k,k===c);});
  ["us","metric"].forEach(function(k){pressed(k,k===u);});
  Object.keys(winds).forEach(function(k){pressed(k,winds[k]===w);});
  extras.forEach(function(k){pressed(k,shown(k)); $(k).disabled=!offered(k); if(model && !offered(k)) gray=true;});
  var s=model && model.alerts_status;
  $("about").textContent=(model?"Version "+model.version+(s && s!=="Disabled"?" · Alerts: "+s.charAt(0).toLowerCase()+s.slice(1):""):"Waiting for the Pi")+". Saved on this screen only."+(gray?" Gray items are not available from the Pi.":"");
}
function choose(key, value) { save(key,value); sync(); later(); }
function turn(key, step) { choose(key,String((nightHour(key)+step+24)%24)); }
function showPage(more) { $("morePage").hidden=!more; $("mainPage").hidden=more; }
function showLevel() {
  $("face").style.setProperty("--night-level",levels[level]/100);
  $("level").textContent=levels[level]+"%";
  $("dimmer").disabled=level===0; $("brighter").disabled=level===levels.length-1;
}
function setAdjusting(on, row) {
  // Night colors show behind the control, even by day.
  clearTimeout(adjustTimer); adjusting=on;
  ["brightness","colors"].forEach(function(k){$(k).classList.toggle("live",on && k===row);});
  panel.classList.toggle("adjusting",on); document.body.classList.toggle("adjusting",on);
  if(on) adjustTimer=setTimeout(function(){setAdjusting(false);},4000);
  lastMinute=""; tick();
}
function adjust(step) {
  level=Math.max(0,Math.min(levels.length-1,level+step));
  save("night",levels[level]); showLevel(); setAdjusting(true,"brightness");
}
function close(){panel.hidden=true;showPage(false);clearTimeout(closeTimer);setAdjusting(false);}
function later(){clearTimeout(closeTimer);closeTimer=setTimeout(close,30000);}
$("start").onclick=begin;
$("clock").onclick=function(){panel.hidden=false;sync();later();};
$("done").onclick=$("doneMore").onclick=close;
$("more").onclick=function(){syncMore();showPage(true);};
$("back").onclick=function(){showPage(false);};
$("fromLess").onclick=function(){turn("from",-1);}; $("fromMore").onclick=function(){turn("from",1);};
$("toLess").onclick=function(){turn("to",-1);}; $("toMore").onclick=function(){turn("to",1);};
["amber","red","white"].forEach(function(k){$(k).onclick=function(){choose("color",k);setAdjusting(true,"colors");};});
["us","metric"].forEach(function(k){$(k).onclick=function(){choose("units",k);};});
Object.keys(winds).forEach(function(k){$(k).onclick=function(){choose("wind",winds[k]);};});
extras.forEach(function(k){$(k).onclick=function(){choose("show."+k,shown(k)?"no":"yes");};});
$("reset").onclick=function(){
  ["from","to","color","units","wind"].concat(extras.map(function(k){return "show."+k;})).forEach(forget);
  sync(); notify("Using the defaults from the Pi");
};
$("dimmer").onclick=function(){adjust(-1);};
$("brighter").onclick=function(){adjust(1);};
panel.addEventListener("click",function(e){ if(e.target===panel) close(); else if(!panel.hidden) later(); });
document.addEventListener("keydown",function(e){if(e.key==="Escape") close();});
$("full").onclick=function(){fullscreen(true);};
$("loop").onclick=function(){wantLoop=!wantLoop; save("loop",wantLoop?"yes":"no");if(wantLoop) {started=true;play();} else audio.pause();sync();};
["auto","day","night"].forEach(function(k){$(k).onclick=function(){mode=k;save("mode",mode);sync();};});
["twelve","twentyfour"].forEach(function(k){$(k).onclick=function(){h24=k==="twentyfour";save("hours",h24?"24":"12");sync();};});
function resume() {
  if(document.hidden) { if(started) note("left"); waiting=false; return; }
  resize(); lastMinute=""; tick(); refresh();
  if(started && wantLoop && audio.paused) { play(); retryAt=clockMs()+RETURN_RETRY; }
  mediaStatus();
}
window.addEventListener("resize",resize);
window.addEventListener("pageshow",resume);
window.addEventListener("focus",resume);
document.addEventListener("visibilitychange",resume);
["fullscreenchange","webkitfullscreenchange"].forEach(function(n){document.addEventListener(n,function(){resize();mediaStatus();});});
resize(); showLevel(); syncMore(); formatters(); tick(); mediaStatus(); refresh();
fetchQuiet();
setInterval(tick,1000);
setInterval(watchLoop,5000);
setInterval(refresh,10000);
})();
