#!/usr/bin/env python3
"""Offline checks with made-up sensors. Run python3 -B tests/check.py from the project root."""
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "source"))
import clock

A, B = "ST-00000021", "ST-00000022"
NOW = 1800000000
EXAMPLE = json.loads((ROOT / "settings.example.json").read_text(encoding="utf-8"))
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

def config(**changes):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "settings.json"
        path.write_text(json.dumps(dict(EXAMPLE, **changes)), encoding="utf-8")
        return clock.load_config(path)

def packet(serial, stamp, temp=20, rain=0, gust=5, strikes=0, km=0):
    return json.dumps({"type": "obs_st", "serial_number": serial, "hub_sn": "HB-00000001",
                       "obs": [[stamp, 0, 2, gust, 180, 3, 1012, temp, 47, 0, 0, 0, rain,
                                1 if rain else 0, km, strikes, 2.5, 1]]})

def strike(serial, stamp, km):
    return json.dumps({"type": "evt_strike", "serial_number": serial, "evt": [stamp, km, 3848]})

class Settings(unittest.TestCase):
    def test_example_is_valid(self):
        self.assertFalse(config()["tempest_udp"])

    def test_public_address_refused(self):
        for address in ("0.0.0.0", "8.8.8.8"):
            with self.assertRaises(ValueError):
                config(listen=address)

    def test_tempest_needs_a_serial(self):
        with self.assertRaises(ValueError):
            config(tempest_udp=True)
        self.assertEqual(config(tempest_udp=True, tempest_serial=" st-00000021 ")["tempest_serial"], A)

    def test_names(self):
        with self.assertRaises(ValueError):
            config(tempest_names=["Cabin"])
        weather = clock.Weather(config(tempest_udp=True, tempest_serial=A, tempest_names={B: "Cabin"}))
        self.assertEqual(weather.sensors[A]["name"], EXAMPLE["place"])
        self.assertEqual(weather.sensors[B]["name"], "Cabin")

    def test_units(self):
        self.assertEqual(config()["wind_unit"], "mph")
        self.assertEqual(config(units="metric")["wind_unit"], "km/h")
        self.assertEqual(config(units="metric", wind_unit="m/s")["wind_unit"], "m/s")
        for bad in ({"units": "celsius"}, {"wind_unit": "knots"}):
            with self.assertRaises(ValueError):
                config(**bad)
        status = clock.Weather(config(units="metric")).snapshot(NOW)
        self.assertEqual((status["units"], status["wind_unit"]), ("metric", "km/h"))

    def test_older_settings_keep_us_units(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            old = {k: v for k, v in EXAMPLE.items()
                   if k not in ("units", "wind_unit", "forecast", "lightning", "gusts")}
            path.write_text(json.dumps(old), encoding="utf-8")
            c = clock.load_config(path)
        self.assertEqual((c["units"], c["wind_unit"]), ("us", "mph"))
        self.assertTrue(c["forecast"] and c["lightning"] and c["gusts"])
        with self.assertRaises(ValueError):
            config(forecast="yes")

class Station(unittest.TestCase):
    def setUp(self):
        self.weather = clock.Weather(config(tempest_udp=True, tempest_serial=A))

    def test_other_station_is_ignored(self):
        self.weather.ingest(packet(B, NOW, 30, 1), NOW)
        self.assertIsNone(self.weather.snapshot(NOW)["active_sensor"])
        self.weather.ingest(packet(A, NOW), NOW)
        self.weather.ingest(packet(B, NOW + 1, 30, 1), NOW + 1)
        result = self.weather.snapshot(NOW + 1)
        self.assertEqual(result["active_sensor"], A)
        self.assertAlmostEqual(result["weather"]["temp"], 68)
        self.assertEqual(result["weather"]["rain_observed_in"], 0)

    def test_stale_and_malformed(self):
        for raw in ("broken", "[]", packet(A, NOW - 900), packet(A, NOW + 900), '{"type":"obs_st"}'):
            self.weather.ingest(raw, NOW)
        self.assertEqual((self.weather.observations, self.weather.invalid), (0, 5))
        self.weather.ingest(packet(A, NOW), NOW)
        self.assertFalse(self.weather.snapshot(NOW + 301)["station"])

    def test_rain_totals(self):
        for minute, rain in ((0, 0.254), (1, 0.254), (1, 0.254), (3, 0.508)):
            stamp = NOW + minute * 60
            self.weather.ingest(packet(A, stamp, rain=rain), stamp)
        result = self.weather.snapshot(NOW + 180)["weather"]
        self.assertAlmostEqual(result["rain_observed_in"], 0.04)
        self.assertEqual(result["rain_missing_minutes"], 1)
        self.assertAlmostEqual(result["rain_rate_in_hr"], 1.2)

    def test_gusts(self):
        self.weather.ingest(packet(A, NOW, gust=10), NOW)
        self.weather.ingest(packet(A, NOW + 60, gust=4), NOW + 60)
        self.assertAlmostEqual(self.weather.snapshot(NOW + 60)["weather"]["gust"], 22.36936)
        self.weather.ingest(packet(A, NOW + 660, gust=4), NOW + 660)
        self.assertAlmostEqual(self.weather.snapshot(NOW + 660)["weather"]["gust"], 8.947744)
        self.weather.config["gusts"] = False
        self.assertIsNone(self.weather.snapshot(NOW + 660)["weather"]["gust"])

    def test_lightning(self):
        self.weather.ingest(strike(B, NOW, 1), NOW)
        self.assertIsNone(self.weather.snapshot(NOW)["lightning"])
        self.weather.ingest(strike(A, NOW, 12), NOW)
        self.weather.ingest(strike(A, NOW + 60, 9), NOW + 60)
        self.assertEqual(self.weather.snapshot(NOW + 60)["lightning"], {"nearest_km": 9, "ttl": 900})
        self.assertIsNone(self.weather.snapshot(NOW + 960)["lightning"])
        # One-minute reports also carry strikes, so an older relay still works.
        self.weather.ingest(packet(A, NOW + 1000, strikes=2, km=20), NOW + 1000)
        self.assertEqual(self.weather.snapshot(NOW + 1000)["lightning"]["nearest_km"], 20)
        self.weather.config["lightning"] = False
        self.assertIsNone(self.weather.snapshot(NOW + 1000)["lightning"])
        for raw in ('{"type":"evt_strike","serial_number":"%s"}' % A, strike(A, NOW - 5000, 3)):
            self.weather.ingest(raw, NOW + 1000)
        self.assertEqual(self.weather.invalid, 2)

    def test_rain_line_stays_between_showers(self):
        self.weather.ingest(packet(A, NOW, rain=0.3), NOW)
        for minute, expected in ((1, True), (29, True), (31, False)):
            stamp = NOW + minute * 60
            self.weather.ingest(packet(A, stamp), stamp)
            self.assertIs(self.weather.snapshot(stamp)["weather"]["rain_recent"], expected)

class Forecast(unittest.TestCase):
    def setUp(self):
        self.zone = os.environ.get("TZ")
        self.set_zone("America/New_York")

    def tearDown(self):
        self.set_zone(self.zone)

    def set_zone(self, name):
        if name is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = name
        time.tzset()

    def at(self, hour, day=10, month=6):
        return time.mktime((2027, month, day, hour, 0, 0, 0, 0, -1))

    def rows(self, now, temp):
        """Hours in the same span the API returns."""
        first = int(now // 86400 - 1) * 86400
        return [(t, temp(time.localtime(t)), 10 * (time.localtime(t).tm_mday % 10) + time.localtime(t).tm_hour / 10)
                for t in range(first, first + 96 * 3600, 3600)]

    def warm(self, t):
        return 50 + t.tm_mday + t.tm_hour / 2

    def test_today_then_tomorrow(self):
        for zone in ("America/New_York", "America/Los_Angeles", "Pacific/Auckland", "Pacific/Honolulu", "Asia/Kolkata"):
            self.set_zone(zone)
            for hour in (0, 7, 17, 18, 23):
                now = self.at(hour)
                result = clock.outlook(self.rows(now, self.warm), now)
                day = 11 if hour >= 18 else 10
                self.assertEqual(result["label"], "Tomorrow" if hour >= 18 else "Today", (zone, hour))
                self.assertAlmostEqual(result["high"], 50 + day + 11.5, delta=0.5)
                self.assertAlmostEqual(result["low"], 50 + day, delta=0.5)
                self.assertAlmostEqual(result["rain_chance"], 10 * (day % 10) + 2.3, delta=0.1)

    def test_daylight_saving_days(self):
        for month, day in ((3, 13), (3, 14), (11, 6), (11, 7)):
            now = self.at(20, day, month)
            result = clock.outlook(self.rows(now, self.warm), now)
            self.assertEqual((result["label"], result["low"]), ("Tomorrow", 50 + day + 1))

    def test_freezing_night(self):
        cold = lambda t: 25 if t.tm_hour == 5 else 45
        for hour, label in ((17, "Today"), (18, "Tonight"), (23, "Tonight"), (3, "Tonight"), (7, "Today")):
            now = self.at(hour)
            result = clock.outlook(self.rows(now, cold), now)
            self.assertEqual((result["label"], result["low"]), (label, 25), hour)
            self.assertIs(result["freezing"], label == "Tonight")

    def test_next_evening_is_not_tonight(self):
        now = self.at(5)
        cold = lambda t: 25 if t.tm_hour >= 18 else 45
        self.assertEqual(clock.outlook(self.rows(now, cold), now)["label"], "Today")

    def test_payload(self):
        rows = clock.forecast_hours({"hourly": {"time": [NOW, NOW + 3600], "temperature_2m": [None, 50.5],
                                                "precipitation_probability": [5, None]}})
        self.assertEqual(rows, [(NOW + 3600, 50.5, None)])
        self.assertIsNone(clock.outlook(rows, NOW))

    def test_switch_and_expiry(self):
        now = self.at(12)
        weather = clock.Weather(config())
        weather.hours, weather.hours_time = self.rows(now, self.warm), now
        self.assertEqual(weather.snapshot(now)["forecast"]["label"], "Today")
        self.assertIsNone(weather.snapshot(now + 7 * 3600)["forecast"])
        weather.config["forecast"] = False
        self.assertIsNone(weather.snapshot(now)["forecast"])
        self.assertIn("hourly=", clock.forecast_url(config()))
        self.assertNotIn("hourly=", clock.forecast_url(config(forecast=False)))

class Web(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        c = config(listen="127.0.0.1")
        c["port"] = 0  # Any free port.
        cls.server = clock.make_server(c)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.url = "http://127.0.0.1:%d" % cls.server.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def get(self, path, **headers):
        return OPENER.open(urllib.request.Request(self.url + path, headers=headers), timeout=5)

    def test_files_and_status(self):
        for path in clock.STATIC:
            with self.get(path) as r:
                self.assertTrue(r.read())
        with self.get("/status") as r:
            self.assertEqual(json.load(r)["version"], clock.VERSION)

    def test_audio_range(self):
        with self.get("/silence.mp3", Range="bytes=0-9") as r:
            self.assertEqual((r.status, len(r.read())), (206, 10))

    def test_nothing_else_is_served(self):
        for path in ("/settings.json", "/clock.py", "/../settings.json"):
            with self.assertRaises(urllib.error.HTTPError) as caught:
                self.get(path)
            self.assertEqual(caught.exception.code, 404)
            caught.exception.close()

class Relay(unittest.TestCase):
    def test_loopback_packet(self):
        weather = clock.Weather(config(tempest_udp=True, tempest_serial=A, tempest_mode="relay"))
        threading.Thread(target=weather.listen, daemon=True).start()
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            for _ in range(30):
                s.sendto(packet(A, int(time.time())).encode(), ("127.0.0.1", 50223))
                if weather.station:
                    break
                time.sleep(0.1)
        if weather.port is None:
            self.skipTest("UDP 50223 is in use")
        self.assertEqual(weather.snapshot(time.time())["udp_port"], 50223)
        self.assertEqual(weather.snapshot(time.time())["active_sensor"], A)

if __name__ == "__main__":
    unittest.main()
