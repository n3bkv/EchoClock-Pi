#!/usr/bin/env python3
"""A small, read-only LAN clock. Raspberry Pi OS, Python 3.8+, stdlib only."""
import argparse
import ipaddress
import json
import math
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
import socket
import threading
import time
import urllib.parse
import urllib.request

BASE = Path(__file__).resolve().parent
VERSION = "1.4.0"
LAN = tuple(ipaddress.ip_network(n) for n in
            ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
STATIC = {"/": ("index.html", "text/html; charset=utf-8"),
          "/clock.js": ("clock.js", "application/javascript; charset=utf-8"),
          "/clock.css": ("clock.css", "text/css; charset=utf-8"),
          "/silence.mp3": ("silence.mp3", "audio/mpeg")}

EVENING = 18            # Local hour when the forecast changes to tomorrow.
FORECAST_TTL = 6*3600
LIGHTNING_TTL = 15*60
GUST_WINDOW = 10*60
RAIN_HOLD = 30*60       # Keep the rain line up between showers.

WIND_UNITS = ("mph", "km/h", "m/s", "kt")

def local(address):
    return any(ipaddress.ip_address(address) in net for net in LAN)

def load_config(path):
    c = json.loads(Path(path).read_text(encoding="utf-8"))
    if not local(c["listen"]) or not 1024 <= int(c["port"]) <= 65535:
        raise ValueError("Use a private IPv4 listen address and a port from 1024 to 65535.")
    if not (-90 <= c["latitude"] <= 90 and -180 <= c["longitude"] <= 180):
        raise ValueError("Check latitude and longitude.")
    for key in ("night_start", "night_end"):
        if type(c[key]) is not int or not 0 <= c[key] <= 23:
            raise ValueError("Night hours use integers from 0 to 23.")
    for key in ("place", "time_zone", "tempest_serial"):
        if not isinstance(c[key], str):
            raise ValueError("Invalid " + key)
    for key in ("tempest_udp", "open_meteo"):
        if not isinstance(c[key], bool):
            raise ValueError("Invalid " + key)
    # Settings files from before 1.3.0 have no unit keys.
    c.setdefault("units", "us")
    if c["units"] not in ("us", "metric"):
        raise ValueError('units must be "us" or "metric"')
    c.setdefault("wind_unit", "auto")
    if c["wind_unit"] == "auto":
        c["wind_unit"] = "km/h" if c["units"] == "metric" else "mph"
    if c["wind_unit"] not in WIND_UNITS:
        raise ValueError("wind_unit must be auto, " + ", ".join(WIND_UNITS))
    # Display extras added in 1.4.0. Older settings files get them switched on.
    for key in ("forecast", "lightning", "gusts"):
        if not isinstance(c.setdefault(key, True), bool):
            raise ValueError(key + " must be true or false")
    c.setdefault("tempest_mode", "auto")
    if c["tempest_mode"] not in ("auto", "relay"):
        raise ValueError('tempest_mode must be "auto" or "relay"')
    # Optional labels for other sensors heard on the network.
    names = c.setdefault("tempest_names", {})
    if not isinstance(names, dict) or not all(isinstance(v, str) for v in names.values()):
        raise ValueError("tempest_names must map ST- serials to names.")
    c["tempest_names"] = {k.strip().upper(): v for k, v in names.items()}
    # Never choose a site by arrival order.
    c["tempest_serial"] = c["tempest_serial"].strip().upper()
    if c["tempest_udp"] and not re.fullmatch(r"ST-[0-9]{1,16}",c["tempest_serial"]):
        raise ValueError("Set tempest_serial to the ST- number for this site.")
    return c

def number(n, lo, hi):
    if type(n) in (int, float) and lo <= n <= hi and math.isfinite(n):
        return n
    raise ValueError("Missing or invalid weather value")

def optional(n, lo, hi):
    try:
        return number(n, lo, hi)
    except ValueError:
        return None

def station_packet(data, serial, now):
    p = data if isinstance(data, dict) else json.loads(data)
    if not isinstance(p, dict) or p.get("type") != "obs_st":
        return None
    if serial and p.get("serial_number") != serial:
        return None
    a = p["obs"][0]
    if not isinstance(a, list) or len(a) < 14:
        return None
    t = number(a[0], now - 300, now + 60)
    wind = optional(a[2], 0, 150)
    gust = optional(a[3], 0, 150)
    mm = optional(a[12], 0, 500)
    strikes = optional(a[15], 1, 100000) if len(a) > 15 else None
    return dict(time=t, temp=number(a[7], -95, 70)*1.8+32,
                humidity=optional(a[8], 0, 100),
                wind=None if wind is None else wind*2.236936,
                gust=None if gust is None else gust*2.236936,
                strike_km=optional(a[14], 0, 100) if strikes else None, strikes=bool(strikes),
                rain=bool(mm) or a[13] in (1, 3), hail=a[13] in (2, 3),
                rain_mm=mm, precip_type=optional(a[13], 0, 3))

def local_day(epoch):
    return time.strftime("%Y-%m-%d", time.localtime(epoch))

class RainLog:
    """Raw one-minute reports received in this session. No synthetic zeros."""
    def __init__(self):
        self.day = None
        self.samples = {}
        self.latest = None

    def add(self, packet):
        # The sample ending at 00:00 belongs to the preceding minute.
        end = int(packet["time"])
        minute = (end + 30) // 60 - 1
        day = local_day(minute*60)
        if day != self.day:
            self.samples.clear()
            self.day = day
        self.latest = minute
        if packet["rain_mm"] is not None:
            self.samples[minute] = packet["rain_mm"]

    def totals(self, now):
        if not self.samples or self.day != local_day(now):
            return {}
        first, last = min(self.samples), self.latest
        missing = last - first + 1 - len(self.samples)
        recent = [mm for i,mm in self.samples.items() if last-60 < i <= last]
        wet = max((i for i,mm in self.samples.items() if mm>0), default=None)
        return dict(rain_recent=wet is not None and now-(wet+1)*60 < RAIN_HOLD,
                    rain_observed_in=round(sum(self.samples.values())/25.4, 6),
                    rain_since=first*60, rain_missing_minutes=missing,
                    rain_samples=len(self.samples),
                    rain_hour_in=round(sum(recent)/25.4,6) if len(recent)==60 else None)


def forecast_url(c):
    query = {
        "latitude": c["latitude"], "longitude": c["longitude"],
        "current": "temperature_2m,relative_humidity_2m,weather_code,wind_speed_10m,is_day,rain,showers",
        "wind_speed_unit": "mph", "temperature_unit": "fahrenheit", "timeformat": "unixtime"
    }
    if c["forecast"]:
        # UTC days from yesterday through the day after tomorrow cover every local time zone.
        query.update(hourly="temperature_2m,precipitation_probability", past_days=1, forecast_days=3)
    return "https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(query)

def forecast_hours(payload):
    """Hourly (time, degrees F, rain chance) rows. Missing temperatures are skipped."""
    h = payload["hourly"]
    rows = []
    for t, temp, chance in zip(h["time"], h["temperature_2m"], h["precipitation_probability"]):
        temp = optional(temp, -150, 160)
        if temp is not None:
            rows.append((int(t), temp, optional(chance, 0, 100)))
    return rows

def outlook(rows, now):
    """One line of forecast: today, tomorrow or a freezing night."""
    hour = time.localtime(now).tm_hour
    if hour >= EVENING or hour < 6:
        # The night runs until 9 AM.
        y, m, d = time.localtime(now)[:3]
        end = time.mktime((y, m, d + (hour >= EVENING), 9, 0, 0, 0, 0, -1))
        night = [temp for t, temp, _ in rows if now-3600 < t <= end]
        if len(night) >= 3 and min(night) <= 32:
            return dict(label="Tonight", high=None, low=min(night), rain_chance=None, freezing=True)
    day = local_day(now)
    label = "Today"
    if hour >= EVENING:
        # Noon tomorrow is safe across daylight saving changes.
        label = "Tomorrow"
        y, m, d = time.localtime(now)[:3]
        day = local_day(time.mktime((y, m, d+1, 12, 0, 0, 0, 0, -1)))
    chosen = [row for row in rows if local_day(row[0]) == day]
    if len(chosen) < 20:
        return None
    temps = [row[1] for row in chosen]
    # Today's rain chance covers the hours still ahead.
    chances = [row[2] for row in chosen if row[2] is not None and row[0] > now-3600]
    return dict(label=label, high=max(temps), low=min(temps),
                rain_chance=max(chances) if chances else None, freezing=False)

def model_packet(payload, now):
    a = payload["current"]
    rain, showers = optional(a.get("rain"),0,500), optional(a.get("showers"),0,500)
    duration = optional(a.get("interval"),60,3600)
    est = None if None in (rain, showers, duration) else (rain + showers)/25.4
    return dict(rain_estimate_in=est, rain_interval_seconds=duration,
                time=number(a["time"], now-3600, now+900),
                temp=number(a["temperature_2m"], -150, 160),
                wind=optional(a.get("wind_speed_10m"), 0, 350),
                humidity=optional(a.get("relative_humidity_2m"), 0, 100),
                code=optional(a.get("weather_code"), 0, 99),
                day=a.get("is_day") == 1)

class Weather:
    def __init__(self, config):
        self.config = config
        self.station = self.model = None
        self.lock = threading.Lock()
        self.gauge = RainLog()
        self.hours, self.hours_time = [], 0
        self.strikes, self.gusts = [], []
        self.selected = config["tempest_serial"]
        self.sensors = {}
        for sid in (self.selected, *config["tempest_names"]):
            if sid:
                self.sensors[sid] = self.new_stats(sid)
        self.path = None
        self.port = None
        self.bind_error = None
        self.packet_count = self.observations = self.invalid = 0
        self.last_packet = self.kind = self.problem = None
        self.udp = "Waiting for Tempest" if config["tempest_udp"] else "Disabled"
        self.web = "Contacting Open-Meteo" if config["open_meteo"] else "Disabled"

    def start(self):
        for flag, job in (("tempest_udp", self.listen), ("open_meteo", self.poll)):
            if self.config[flag]:
                threading.Thread(target=job, daemon=True).start()

    def open_socket(self):
        if self.config.get("tempest_mode", "auto") == "auto":
            udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                # Linux can deliver a broadcast to all cooperating UDP readers.
                udp.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                udp.bind(("", 50222))
                self.port, self.path = 50222, "Tempest UDP"
                return udp
            except OSError as ex:
                udp.close()
                self.bind_error = str(ex)
                print("UDP 50222:", str(ex), flush=True)
        udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            udp.bind(("127.0.0.1", 50223))
        except OSError:
            udp.close()
            raise
        self.port, self.path = 50223, "Node-RED relay"
        return udp

    def new_stats(self, serial):
        fallback = self.config["place"] if serial == self.selected else "Other"
        return {"name":self.config["tempest_names"].get(serial, fallback),
                "selected":serial == self.selected, "packets":0, "observations":0,
                "last_packet":None, "last_observation":None, "last_kind":None}

    def add_strike(self, t, km, now):
        self.strikes = [s for s in self.strikes if now-s[0] < LIGHTNING_TTL][-500:]
        self.strikes.append((t, km))

    def sensor_summary(self, now):
        result = {}
        for sid, stats in self.sensors.items():
            record = stats.copy()
            for key in ("last_packet","last_observation"):
                timestamp = record.pop(key)
                record[key+"_age_s"] = None if timestamp is None else max(0,int(now-timestamp))
            result[sid] = record
        return result

    def ingest(self, raw, now, sender=None):
        self.packet_count += 1
        self.last_packet = now
        try:
            msg = json.loads(raw)
            if not isinstance(msg, dict):
                raise ValueError()
            kind = msg.get("type")
            self.kind = kind if kind in ("obs_st","rapid_wind","hub_status","device_status",
                                          "evt_precip","evt_strike","obs_air","obs_sky") else "other"
            serial = msg.get("serial_number")
            if not isinstance(serial,str) or not re.fullmatch(r"ST-[0-9]{1,16}",serial):
                if kind=="obs_st":
                    self.invalid += 1
                return
            with self.lock:
                if serial not in self.sensors and len(self.sensors)<12:
                    self.sensors[serial] = self.new_stats(serial)
                stats = self.sensors.get(serial)
                if stats is not None:
                    stats.update(last_packet=now, last_kind=self.kind, packets=stats["packets"]+1)
                    if kind == "obs_st":
                        if not stats["observations"]:
                            print("Heard obs_st from %s %s via %s (%s)" %
                                  (stats["name"],serial,sender or self.path,
                                   "selected" if serial==self.selected else "ignored"),flush=True)
                        stats.update(last_observation=now,observations=stats["observations"]+1)
            if kind == "evt_strike" and serial == self.selected:
                event = msg["evt"]
                when = number(event[0], now - LIGHTNING_TTL, now + 60)
                with self.lock:
                    self.add_strike(when, optional(event[1], 0, 100), now)
                return
            if kind != "obs_st" or serial != self.selected:
                return
            obs = msg["obs"][0]
            if not isinstance(obs, list) or len(obs) < 14:
                raise ValueError()
            if optional(obs[0], now - 300, now + 60) is None:
                self.problem = "Stale or future observation. Check Pi time."
                self.invalid += 1
                return
            packet = station_packet(msg, self.selected, now)
            if packet is None:
                raise ValueError()
        except (KeyError, TypeError, ValueError, IndexError, OverflowError, RecursionError):
            self.invalid += 1
            self.problem = "Invalid Tempest data"
            return
        with self.lock:
            if self.station and packet["time"] <= self.station["time"] and self.station["time"] <= now+60:
                return
            if self.station is None:
                metric = self.config["units"] == "metric"
                print("Receiving Tempest observations via %s. %.1f %s" %
                      (self.path, (packet["temp"]-32)/1.8 if metric else packet["temp"],
                       "C" if metric else "F"), flush=True)
            self.observations += 1
            self.station = packet
            self.gauge.add(packet)
            if packet["strikes"]:
                self.add_strike(packet["time"], packet["strike_km"], now)
            if packet["gust"] is not None:
                self.gusts = [g for g in self.gusts if packet["time"]-g[0] < GUST_WINDOW]
                self.gusts.append((packet["time"], packet["gust"]))
            self.udp = "Received"
            self.problem = None

    def listen(self):
        try:
            udp = self.open_socket()
        except OSError as ex:
            self.udp = "UDP 50223 unavailable"
            self.problem = str(ex)
            print(self.udp, str(ex), flush=True)
            return
        with udp:
            self.udp = "Waiting for obs_st" if self.port == 50222 else "Waiting for Node-RED relay"
            print("Listening for %s on port %s. Selected %s %s." %
                  (self.path,self.port,self.config["place"],self.selected), flush=True)
            while True:
                try:
                    raw, addr = udp.recvfrom(8192)
                    if local(addr[0]) and (self.port == 50222 or addr[0] == "127.0.0.1"):
                        self.ingest(raw, time.time(), addr[0])
                except OSError:
                    time.sleep(3)

    def poll(self):
        url = forecast_url(self.config)
        while True:
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "EchoClockPi/" + VERSION})
                with urllib.request.urlopen(req, timeout=10) as r:
                    payload = json.loads(r.read(65536))
                self.model = model_packet(payload, time.time())
                if self.config["forecast"]:
                    try:
                        rows = forecast_hours(payload)
                        self.hours, self.hours_time = rows, time.time()
                    except (KeyError, TypeError, ValueError) as err:
                        print("Forecast unavailable (" + type(err).__name__ + ").", flush=True)
                if self.web != "Received":
                    print("Received regional weather for %s." % self.config["place"], flush=True)
                self.web = "Received"
                time.sleep(900)
            except Exception as err:
                message = "Unavailable (" + type(err).__name__ + ")"
                if self.web != message:
                    print("Open-Meteo " + message + ". Retrying in 3 minutes.", flush=True)
                self.web = message
                time.sleep(180)

    def snapshot(self, now):
        with self.lock:
            return self._snapshot(now)

    def _snapshot(self, now):
        c = self.config
        station, model = self.station, self.model
        if station and not -60 <= now - station["time"] < 300:
            station = None
        if model and not -900 <= now - model["time"] < 3600:
            model = None
        latest = station or model
        out = {key: c[key] for key in ("place", "time_zone", "night_start", "night_end",
                                      "units", "wind_unit")}
        out.update(version=VERSION, station=bool(station), regional=bool(model),
                   udp_status="Stale" if self.station and not station else self.udp,
                   regional_status="Stale" if self.model and not model else self.web,
                   weather=None)
        out.update(temperature_source=self.path if station else "Open-Meteo" if model else None,
                   udp_port=self.port, udp_mode=self.path, udp_bind_error=self.bind_error,
                   udp_packets=self.packet_count, last_packet_type=self.kind,
                   last_packet_age_s=None if self.last_packet is None else int(now-self.last_packet),
                   observations=self.observations, invalid_packets=self.invalid, udp_issue=self.problem,
                   observation_age_s=int(now-self.station["time"]) if self.station else None)
        out.update(target_sensor=self.selected, active_sensor=self.selected if station else None,
                   sensors=self.sensor_summary(now))
        if latest:
            weather = dict(latest)
            weather["ttl"] = latest["time"] + (300 if station else 3600) - now
            if station:
                weather.update(self.gauge.totals(now))
                mm = station["rain_mm"]
                gusts = [g for t, g in self.gusts if now-t < GUST_WINDOW]
                weather["gust"] = max(gusts) if gusts and c["gusts"] else None
                weather["rain_rate_in_hr"] = None if mm is None or now-station["time"]>120 else mm*60/25.4
            if model:
                weather.update(code=model["code"], day=model["day"],
                               model_ttl=model["time"] + 3600 - now)
            out["weather"] = weather
        out["forecast"] = out["lightning"] = None
        if c["forecast"] and self.hours and now-self.hours_time < FORECAST_TTL:
            out["forecast"] = outlook(self.hours, now)
        recent = [s for s in self.strikes if now-s[0] < LIGHTNING_TTL]
        if c["lightning"] and recent:
            near = [km for _, km in recent if km is not None]
            out["lightning"] = dict(nearest_km=min(near) if near else None,
                                    ttl=max(t for t, _ in recent) + LIGHTNING_TTL - now)
        return out

class Server(ThreadingHTTPServer):
    def verify_request(self, request, client_address):
        request.settimeout(8)
        return local(client_address[0])

class Handler(BaseHTTPRequestHandler):
    server_version = "EchoClock/" + VERSION
    sys_version = ""
    def log_message(self, *args):
        pass

    def do_HEAD(self):
        self.serve(False)

    def do_GET(self):
        self.serve(True)

    def serve(self, send):
        path = self.path.partition("?")[0]
        if path == "/status":
            data = json.dumps(self.server.weather.snapshot(time.time()),
                              allow_nan=False).encode("utf-8")
            kind = "application/json"
        elif path in self.server.assets:
            data, kind = self.server.assets[path]
        else:
            return self.send_error(404)
        if path == "/" and send:
            print("Clock opened from " + self.client_address[0], flush=True)
        code = 200
        size = len(data)
        audio = path == "/silence.mp3"
        rng = self.headers.get("Range") if audio else None
        if rng:
            parts = re.fullmatch(r"bytes=(\d{0,12})-(\d{0,12})", rng)
            if not parts or not any(parts.groups()):
                return self.send_error(416)
            a, b = parts.groups()
            start = int(a) if a else max(0, size-int(b))
            end = min(size-1, int(b)) if a and b else size-1
            if start > end:
                self.send_response(416)
                self.send_header("Content-Range", "bytes */%d" % size)
                self.end_headers()
                return
            code = 206
            data = data[start:end+1]
        self.send_response(code)
        if audio:
            self.send_header("Accept-Ranges", "bytes")
        if code == 206:
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "private, max-age=86400" if audio else "no-store")
        self.send_header("Content-Security-Policy", "default-src 'self'; media-src 'self' blob:; object-src 'none'; frame-ancestors 'none'; base-uri 'none'")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if send:
            try:
                self.wfile.write(data)
            except (OSError, TimeoutError):
                pass

def make_server(c):
    assets = {url: ((BASE / name).read_bytes(), kind) for url, (name, kind) in STATIC.items()}
    http = Server((c["listen"], c["port"]), Handler)
    http.assets = assets
    http.weather = Weather(c)
    return http

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default=BASE.parent / "settings.json")
    parser.add_argument("--preview", action="store_true", help="Listen only on this computer and skip local UDP")
    args = parser.parse_args()
    path = Path(args.config)
    if args.preview and not path.exists():
        path = BASE.parent / "settings.example.json"
    try:
        config = load_config(path)
    except FileNotFoundError:
        raise SystemExit("%s not found. Copy settings.example.json to settings.json and edit it." % path)
    except KeyError as err:
        raise SystemExit("Missing setting %s in %s" % (err, path))
    except (TypeError, ValueError) as err:
        raise SystemExit("Check %s. %s" % (path, err))
    # Honor the selected time zone for midnight, even on a UTC Pi.
    import os
    os.environ["TZ"] = config["time_zone"]
    time.tzset()
    if args.preview:
        config.update(listen="127.0.0.1", tempest_udp=False)
    try:
        server = make_server(config)
    except OSError as err:
        raise SystemExit("Could not open %s:%s. Check the Pi address and available port. %s"
                         % (config["listen"], config["port"], err))
    with server:
        print("\nOpen in Silk   http://%s:%s/\n" % server.server_address, flush=True)
        server.weather.start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\nClock stopped.")
