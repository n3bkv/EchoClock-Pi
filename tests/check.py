#!/usr/bin/env python3
"""Offline checks with made-up sensors. Run python3 -B tests/check.py from the project root."""
import json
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

def packet(serial, stamp, temp=20, rain=0):
    return json.dumps({"type": "obs_st", "serial_number": serial, "hub_sn": "HB-00000001",
                       "obs": [[stamp, 0, 2, 5, 180, 3, 1012, temp, 47, 0, 0, 0, rain,
                                1 if rain else 0, 0, 0, 2.5, 1]]})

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
            old = {k: v for k, v in EXAMPLE.items() if k not in ("units", "wind_unit")}
            path.write_text(json.dumps(old), encoding="utf-8")
            c = clock.load_config(path)
        self.assertEqual((c["units"], c["wind_unit"]), ("us", "mph"))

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
