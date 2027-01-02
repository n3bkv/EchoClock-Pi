#!/usr/bin/env python3
"""Offline checks with made-up sensors. Run python3 -B tests/check.py from the project root."""
import calendar
from datetime import datetime, timedelta, timezone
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
                   if k not in ("units", "wind_unit", "forecast", "lightning", "gusts",
                                "alerts", "rain_timing", "moon_phase")}
            path.write_text(json.dumps(old), encoding="utf-8")
            c = clock.load_config(path)
        self.assertEqual((c["units"], c["wind_unit"]), ("us", "mph"))
        self.assertTrue(c["forecast"] and c["lightning"] and c["gusts"])
        self.assertTrue(c["alerts"] and c["rain_timing"] and c["moon_phase"])
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            path.write_text(json.dumps(dict(old, open_meteo=False)), encoding="utf-8")
            self.assertFalse(clock.load_config(path)["alerts"])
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

    def test_rain_levels_match_tempest(self):
        # Rates in mm per hour at each published boundary.
        for rate, name in ((0, None), (0.24, "Very light"), (0.25, "Light"), (0.99, "Light"), (1, "Moderate"),
                           (3.99, "Moderate"), (4, "Heavy"), (15.9, "Heavy"), (16, "Very heavy"),
                           (49.9, "Very heavy"), (50, "Extreme"), (200, "Extreme")):
            self.assertEqual(clock.rain_level(rate/60), name, rate)
        self.assertIsNone(clock.rain_level(None))
        self.weather.ingest(packet(A, NOW, rain=0.1), NOW)
        self.assertEqual(self.weather.snapshot(NOW)["weather"]["rain_level"], "Heavy")
        # An old report does not describe the rain now.
        self.assertIsNone(self.weather.snapshot(NOW + 121)["weather"]["rain_level"])

    def test_trace_rain_lets_the_forecast_back_sooner(self):
        self.weather.ingest(packet(A, NOW, rain=0.02), NOW)
        for minute, expected in ((4, True), (6, False)):
            stamp = NOW + minute * 60
            self.weather.ingest(packet(A, stamp), stamp)
            self.assertIs(self.weather.snapshot(stamp)["weather"]["rain_recent"], expected)
        # Drops that add up to 0.01 inch count as a shower.
        for minute in range(7, 20):
            self.weather.ingest(packet(A, NOW + minute * 60, rain=0.02), NOW + minute * 60)
        stamp = NOW + 45 * 60
        self.weather.ingest(packet(A, stamp), stamp)
        self.assertTrue(self.weather.snapshot(stamp)["weather"]["rain_recent"])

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
            rows = [(t, temp, 0) for t, temp, _ in self.rows(now, self.warm)]
            result = clock.outlook(rows, now)
            self.assertEqual((result["label"], result["low"]), ("Tomorrow", 50 + day + 1))

    def test_freezing_night(self):
        cold = lambda t: 25 if t.tm_hour == 5 else 45
        for hour, label in ((17, "Today"), (18, "Tonight"), (23, "Tonight"), (3, "Tonight"), (7, "Today")):
            now = self.at(hour)
            result = clock.outlook(self.rows(now, cold), now)
            self.assertEqual((result["label"], result["low"]), (label, 25), hour)
            self.assertIs(result["freezing"], label == "Tonight")

    def evening(self, hour, chances, temp=lambda t: 55):
        """Outlook at an hour on June 10. Keys are (day, hour)."""
        now = self.at(hour)
        rows = [(t, c, chances.get((time.localtime(t).tm_mday, time.localtime(t).tm_hour), 5))
                for t, c, _ in self.rows(now, temp)]
        return clock.outlook(rows, now)

    def test_rain_this_evening(self):
        result = self.evening(18, {(10, 21): 70, (11, 15): 90})
        self.assertEqual((result["label"], result["low"], result["rain_chance"], result["rain_at"]),
                         ("Tonight", 55, 70, self.at(21)))
        # A small chance or rain already past leaves tomorrow in place.
        for hour, chances in ((18, {(10, 21): 29}), (22, {(10, 21): 70}), (18, {(10, 17): 70})):
            self.assertEqual(self.evening(hour, chances)["label"], "Tomorrow")
        # Rain after midnight is on tomorrow's line.
        result = self.evening(20, {(11, 3): 70})
        self.assertEqual((result["label"], result["rain_at"]), ("Tomorrow", self.at(3, 11)))
        # Before 6 PM, today's line covers the evening.
        result = self.evening(17, {(10, 21): 70})
        self.assertEqual((result["label"], result["rain_at"]), ("Today", self.at(21)))

    def test_rain_on_a_freezing_night(self):
        cold = lambda t: 30 if t.tm_hour == 5 else 40
        for hour, when in ((18, (10, 21)), (18, (11, 3)), (2, (10, 4))):
            result = self.evening(hour, {when: 60}, cold)
            self.assertEqual((result["label"], result["low"], result["freezing"], result["rain_chance"]),
                             ("Tonight", 30, True, 60))
        self.assertIsNone(self.evening(18, {(11, 15): 60}, cold)["rain_chance"])

    def test_next_evening_is_not_tonight(self):
        now = self.at(5)
        cold = lambda t: 25 if t.tm_hour >= 18 else 45
        self.assertEqual(clock.outlook(self.rows(now, cold), now)["label"], "Today")

    def test_payload(self):
        rows = clock.forecast_hours({"hourly": {"time": [NOW, NOW + 3600], "temperature_2m": [None, 50.5],
                                                "precipitation_probability": [5, None]}})
        self.assertEqual(rows, [(NOW + 3600, 50.5, None)])
        self.assertIsNone(clock.outlook(rows, NOW))

    def test_rain_timing(self):
        now = self.at(8)
        def rows(chances):
            return [(t, 60, chances.get(time.localtime(t).tm_hour, 5) if clock.local_day(t) == clock.local_day(now) else 99)
                    for t, _, _ in self.rows(now, self.warm)]
        hour = lambda chances: clock.outlook(rows(chances), now)
        self.assertEqual(hour({15: 60, 16: 80, 17: 80})["rain_at"], self.at(16))
        self.assertIsNone(hour({16: 29})["rain_at"])
        self.assertIsNone(hour({8: 80, 16: 60})["rain_at"])
        # Hours already past do not count.
        self.assertEqual(hour({5: 90, 16: 40})["rain_at"], self.at(16))
        weather = clock.Weather(config(rain_timing=False))
        weather.hours, weather.hours_time = rows({16: 80}), now
        self.assertIsNone(weather.snapshot(now)["forecast"]["rain_at"])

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

class Moon(unittest.TestCase):
    def test_known_phases(self):
        # Eclipses in 2026 mark exact new and full moons.
        for y, mo, d, h, mi, expected in ((2026, 8, 12, 17, 37, 0), (2026, 8, 28, 4, 18, 0.5), (2026, 3, 3, 11, 38, 0.5)):
            phase = clock.moon_phase(calendar.timegm((y, mo, d, h, mi, 0)))
            self.assertLess(abs((phase - expected + 0.5) % 1 - 0.5), 0.003)

    def test_switch_and_hemisphere(self):
        self.assertFalse(clock.Weather(config()).snapshot(NOW)["moon"]["south"])
        self.assertTrue(clock.Weather(config(latitude=-36.8, longitude=174.8)).snapshot(NOW)["moon"]["south"])
        self.assertIsNone(clock.Weather(config(moon_phase=False)).snapshot(NOW)["moon"])

def alert(event, ends=3600, onset=-60, expires=1800, **extra):
    iso = lambda s: None if s is None else datetime.fromtimestamp(NOW + s, timezone(timedelta(hours=-5))).isoformat()
    return {"properties": dict({"event": event, "status": "Actual", "messageType": "Alert", "severity": "Moderate",
                                "onset": iso(onset), "ends": iso(ends), "expires": iso(expires), "parameters": {}}, **extra)}

class Features(unittest.TestCase):
    def test_what_each_screen_can_show(self):
        offer = lambda **changes: clock.Weather(config(**changes)).snapshot(NOW)["features"]
        self.assertEqual(offer(), dict(forecast=True, alerts=True, lightning=False, gusts=False, moon=True))
        self.assertEqual(offer(tempest_udp=True, tempest_serial=A, open_meteo=False, latitude=51.5, longitude=-0.1, moon_phase=False),
                         dict(forecast=False, alerts=False, lightning=True, gusts=True, moon=False))

class Alerts(unittest.TestCase):
    def names(self, *items):
        return [row["event"] for row in clock.alert_rows({"features": list(items)}, NOW)]

    def test_only_warnings_and_advisories(self):
        self.assertEqual(self.names(alert("Tornado Watch"), alert("Special Weather Statement"), alert("Air Quality Alert"),
                                    alert("Hazardous Weather Outlook"), alert("Wind Advisory"), alert("Flood Warning")),
                         ["Flood Warning", "Wind Advisory"])
        self.assertEqual(self.names(alert("Wind Advisory"), alert("Evacuation Immediate")),
                         ["Evacuation Immediate", "Wind Advisory"])

    def test_most_serious_first(self):
        self.assertEqual(self.names(alert("Dense Fog Advisory"), alert("Winter Storm Warning", severity="Severe"),
                                    alert("Tornado Warning", severity="Extreme")),
                         ["Tornado Warning", "Winter Storm Warning", "Dense Fog Advisory"])

    def test_tests_cancellations_and_junk(self):
        gone = {"VTEC": ["/O.CAN.KOKX.WI.Y.0001.000000T0000Z-270115T1100Z/"]}
        self.assertEqual(self.names(alert("Tornado Warning", status="Test"), alert("Wind Advisory", messageType="Cancel"),
                                    alert("Wind Advisory", parameters=gone), alert("Wind Advisory", ends=-5),
                                    alert("<b>Bad</b> Warning"), alert(None), {}, None,
                                    alert("Heat Advisory", ends=None, expires=None, onset=None)), ["Heat Advisory"])

    def test_statement_that_continues_a_warning(self):
        live = {"VTEC": ["/O.CON.KOKX.TO.W.0003.000000T0000Z-270115T1100Z/"]}
        self.assertEqual(self.names(alert("Severe Weather Statement", parameters=live)), ["Tornado Warning"])

    def test_timing(self):
        weather = clock.Weather(config())
        weather.alerts = clock.alert_rows({"features": [alert("Wind Advisory", ends=8*3600),
                                                        alert("Flood Advisory", ends=None, severity="Minor")]}, NOW)
        weather.alerts_time = NOW
        now = weather.snapshot(NOW)["alert"]
        self.assertEqual((now["event"], now["ends"], now["others"]), ("Wind Advisory", NOW + 8*3600, ["Flood Advisory"]))
        # Without the internet an alert is kept for a limited time.
        self.assertEqual(now["ttl"], 6*3600)
        self.assertEqual(weather.snapshot(NOW + 1801)["alert"]["others"], [])
        self.assertIsNone(weather.snapshot(NOW + 6*3600)["alert"])
        weather.config["alerts"] = False
        self.assertIsNone(weather.snapshot(NOW)["alert"])

    def test_place(self):
        self.assertEqual(clock.alert_url(config()), "https://api.weather.gov/alerts/active?point=40.71,-74.01")
        self.assertTrue(clock.nws_covers(config()))
        self.assertTrue(clock.nws_covers(config(latitude=21.3, longitude=-157.8)))
        self.assertFalse(clock.nws_covers(config(latitude=51.5, longitude=-0.1)))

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
