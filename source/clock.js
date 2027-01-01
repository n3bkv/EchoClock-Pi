(function () {
"use strict";
var $ = function (id) { return document.getElementById(id); };
var audio = $("quiet"), panel = $("panel"), started = false, wantLoop = true, hasFailed = false;
var wasPlaying = false, toastTimer, closeTimer, lastMinute = "", clockFmt, dateFmt;
// The browser time zone applies until the Pi sends its settings.
var cfg = {place:"",night_start:22,night_end:7};
var model = null, received = 0, offline = false, counter = 0, lastState = "";
function stored(key, fallback) { try {return localStorage.getItem("clock."+key) || fallback;} catch(e) {return fallback;} }
function save(key, v) { try {localStorage.setItem("clock."+key,v);} catch(e) {} }
var mode = stored("mode","auto"), h24 = stored("hours","12") === "24";
wantLoop = stored("loop","yes") === "yes";
function resize() { $("face").style.fontSize = Math.min(window.innerHeight / 100, window.innerWidth / 200) + "px"; }
function notify(message) {
  clearTimeout(toastTimer); $("message").textContent = message; $("message").hidden = false;
  toastTimer = setTimeout(function () { $("message").hidden = true; }, 3500);
}
function formatters() {
  try {
    clockFmt = new Intl.DateTimeFormat("en-GB",{timeZone:cfg.time_zone,hour:"2-digit",minute:"2-digit",hour12:false});
    dateFmt = new Intl.DateTimeFormat("en-US",{timeZone:cfg.time_zone,weekday:"long",month:"long",day:"numeric"});
  } catch(e) { clockFmt = dateFmt = null; }
  lastMinute = "";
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
    var a=cfg.night_start,b=cfg.night_end;
    var night=a>b ? (h>=a || h<b) : (h>=a && h<b);
    document.body.classList.toggle("night", mode==="night" || (mode==="auto" && night));
    $("date").textContent=date;
    draw((h24?("0"+h).slice(-2):String(h%12||12))+":"+("0"+m).slice(-2), h24?"":(h>=12?"PM":"AM"));
    lastMinute=key;
  }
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
var cloud='<path stroke="var(--cool)" fill="#000" d="M18 48a12 12 0 1 1 2-24 17 17 0 0 1 33 4 10 10 0 0 1-3 20Z"/>';
var bolt='<path d="M37 34L26 48h12l-9 13"/>';
var drops='<path stroke="var(--cool)" d="M22 55l-2 5m14-5-2 5m14-5-2 5"/>';
var thermometer='<path d="M22 37V14a8 8 0 1 1 16 0v23a13 13 0 1 1-16 0Z M30 22v26m16-33h8m-8 10h5"/><circle cx="30" cy="47" r="5" fill="currentColor"/>';
function condition(w, regional) {
  if (w.hail) return ["Hail",cloud+drops];
  if (w.rain) return ["Rain",cloud+drops];
  var c=w.code;
  if(!regional || c==null) return [w.humidity==null?"Outside":Math.round(w.humidity)+"% humidity",thermometer];
  if(c<=1) return [w.day?"Sunny":"Clear",w.day?sun:moon];
  if(c===2) return ["Partly cloudy",'<g transform="translate(0 -1) scale(.68)">'+(w.day?sun:moon)+'</g><g transform="translate(4 12) scale(.92)">'+cloud+'</g>'];
  if(c===3) return ["Overcast",cloud];
  if(c<=48) return ["Fog",'<path stroke="var(--cool)" d="M6 20h42M15 32h43M6 44h42"/>'];
  if(c<=57) return ["Drizzle",cloud+drops];
  if((c>=71 && c<=77)||c===85||c===86) return ["Snow",cloud+'<path d="M23 57h.1M35 57h.1M47 57h.1"/>'];
  if(c>=95) return ["Thunderstorms",cloud+bolt];
  return [c>=80?"Showers":"Rain",cloud+drops];
}
// The Pi reports degrees F, mph and inches. Convert only for display.
function metric() { return cfg.units==="metric"; }
function degrees(f) { return Math.round(metric()?(f-32)/1.8:f)+0; }
function windSpeed(mph) {
  var unit=cfg.wind_unit || "mph", factor={"km/h":1.609344,"m/s":0.44704,"kt":0.868976}[unit] || 1;
  return Math.round(mph*factor)+" "+unit;
}
function rainAmount(n) {
  if(metric()) { n*=25.4; return (n>0 && n<0.05 ? "<0.1" : n.toFixed(1))+" mm"; }
  return (n>0 && n<0.005 ? "<0.01" : n.toFixed(2))+" in";
}
function gustText(w) {
  // Mention gusts only when they stand out from the steady wind.
  if(w.gust==null || w.gust-w.wind<5) return "";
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
function showRain(w,valid,age) {
  var one="",two="",note="",f=valid && model.forecast,dry=true;
  if(valid && model.station) {
    dry=!w.rain && !w.hail && !w.rain_recent;
    if(w.rain_rate_in_hr!=null && model.observation_age_s+age<=120) {
      one=rainAmount(w.rain_rate_in_hr)+"/hr";
    } else {
      one="Rain rate unavailable";
    }
    if(w.rain_observed_in!=null) {
      two=rainAmount(w.rain_observed_in)+" "+since(w.rain_since)+(w.rain_missing_minutes?"*":"");
    }
    if(w.rain_missing_minutes) note="* Partial total. "+w.rain_missing_minutes+" missing min.";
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
    note=(model.station && two?"Rain "+two+". ":"")+"Forecast by Open-Meteo.";
    one=f.label+" "+(f.high==null?"":degrees(f.high)+"° / ")+degrees(f.low)+"°";
    two=f.freezing?"Freezing overnight":(f.rain_chance==null?"":"Rain "+Math.round(f.rain_chance)+"%");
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
  $("location").textContent=cfg.place+(station?(model.udp_port===50223?"  ·  Tempest via Node-RED":"  ·  Tempest UDP"):"")+(offline?"  ·  Pi offline":"");
  if(!valid) {
    $("waiting").textContent=(!offline && model && model.regional_status==="Contacting Open-Meteo")?"Checking weather…":"Weather unavailable";
  } else {
    var wx=condition(w,sky), strike=model.lightning && age<model.lightning.ttl;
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
      renderWeather();
    } catch(e) { fail(); }
  };
  req.onerror=req.ontimeout=fail;
  req.send();
}
function pressed(id,v) { $(id).setAttribute("aria-pressed",v?"true":"false"); }
function mediaStatus() {
  var active=!audio.paused && !audio.ended && wasPlaying;
  $("start").hidden=started && (!wantLoop || active || (!hasFailed && !audio.paused));
  $("start").innerHTML='<span aria-hidden="true">▶︎</span> '+(started?"Resume clock":"Start clock");
  $("mediaInfo").textContent=!wantLoop?"Silent loop off. Silk may close when idle.":(active?"Silent loop playing":(hasFailed?"Playback unavailable. Tap Resume clock to retry.":"Silent loop paused"));
  $("loop").textContent=wantLoop?"Loop on":"Loop off"; pressed("loop",wantLoop);
  $("full").textContent=document.fullscreenElement || document.webkitFullscreenElement?"Exit full screen":"Full screen";
}
function playbackFailed() { hasFailed=true; wasPlaying=false; mediaStatus(); }
function play() {
  if (!wantLoop) return mediaStatus();
  hasFailed=false;
  try {
    if(audio.error) audio.load();
    var p=audio.play();
    if(p && p.catch) p.catch(playbackFailed);
  } catch(e) { playbackFailed(); }
  mediaStatus();
}
audio.addEventListener("playing",function(){wasPlaying=true;hasFailed=false;mediaStatus();});
audio.addEventListener("pause",function(){wasPlaying=false;mediaStatus();});
audio.addEventListener("error",playbackFailed);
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
  $("schedule").textContent="Auto dims "+cfg.night_start+":00 to "+cfg.night_end+":00. ";
  mediaStatus(); lastMinute=""; tick(); if(model) renderWeather();
}
function close(){panel.hidden=true;clearTimeout(closeTimer);tick();}
function later(){clearTimeout(closeTimer);closeTimer=setTimeout(close,30000);}
$("start").onclick=begin;
$("clock").onclick=function(){panel.hidden=false;sync();later();};
$("done").onclick=close;
panel.addEventListener("click",function(e){ if(e.target===panel) close(); else if(!panel.hidden) later(); });
document.addEventListener("keydown",function(e){if(e.key==="Escape") close();});
$("full").onclick=function(){fullscreen(true);};
$("loop").onclick=function(){wantLoop=!wantLoop; save("loop",wantLoop?"yes":"no");if(wantLoop) {started=true;play();} else audio.pause();sync();};
["auto","day","night"].forEach(function(k){$(k).onclick=function(){mode=k;save("mode",mode);sync();};});
["twelve","twentyfour"].forEach(function(k){$(k).onclick=function(){h24=k==="twentyfour";save("hours",h24?"24":"12");sync();};});
function resume() {
  if(document.hidden) return;
  resize(); lastMinute=""; tick(); refresh();
  if(started && wantLoop && audio.paused) play();
}
window.addEventListener("resize",resize);
window.addEventListener("pageshow",resume);
window.addEventListener("focus",resume);
document.addEventListener("visibilitychange",resume);
["fullscreenchange","webkitfullscreenchange"].forEach(function(n){document.addEventListener(n,function(){resize();mediaStatus();});});
resize(); formatters(); tick(); mediaStatus(); refresh();
setInterval(tick,1000);
setInterval(refresh,10000);
})();
