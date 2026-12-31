#!/usr/bin/env python3
"""Read local Tempest broadcasts for a fixed period. No root access or installs."""
import collections
import json
import math
from pathlib import Path
import re
import socket
import sys
import time

def load_sites():
    """Label sensors from settings.json when it is present."""
    try:
        c = json.loads((Path(__file__).resolve().parent / "settings.json").read_text(encoding="utf-8"))
        sites = {k.strip().upper(): str(v) for k, v in c.get("tempest_names", {}).items()}
        if c.get("tempest_serial"):
            sites.setdefault(c["tempest_serial"].strip().upper(), c.get("place", "Selected"))
        return sites
    except FileNotFoundError:
        return {}
    except (AttributeError, OSError, TypeError, ValueError) as ex:
        print("Ignoring settings.json. " + str(ex))
        return {}

def use_metric():
    try:
        c = json.loads((Path(__file__).resolve().parent / "settings.json").read_text(encoding="utf-8"))
        return c.get("units") == "metric"
    except (AttributeError, OSError, ValueError):
        return False

SITES = load_sites()
METRIC = use_metric()

def label(value):
    if isinstance(value, str) and re.fullmatch(r"(?:ST|HB|AR|SK)-[0-9]{1,16}", value):
        return value
    return "unknown"

def main(seconds):
    rows = {}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("255.255.255.255", 50222))
        except OSError as ex:
            raise SystemExit("Could not share the broadcast socket. Existing processes left running. " + str(ex))
        end = time.monotonic() + seconds
        print("Checking 255.255.255.255 UDP 50222 for %d seconds..." % seconds, flush=True)
        while time.monotonic() < end:
            s.settimeout(max(0.1,end-time.monotonic()))
            try:
                raw, addr = s.recvfrom(8192)
                msg = json.loads(raw)
                if not isinstance(msg, dict):
                    continue
                typ = msg.get("type")
                if typ not in ("hub_status","device_status","rapid_wind","obs_st","evt_strike","evt_precip"):
                    continue
                sensor = label(msg.get("serial_number"))
                hub = sensor if typ=="hub_status" else label(msg.get("hub_sn"))
                key = (addr[0],hub,sensor)
                if key not in rows and len(rows)>=32:
                    continue
                counts = rows.setdefault(key,collections.Counter())
                counts[typ] += 1
                if typ=="obs_st":
                    a = msg["obs"][0]
                    temp = float(a[7]) if METRIC else float(a[7])*1.8 + 32
                    age = time.time()-float(a[0])
                    if math.isfinite(temp) and math.isfinite(age):
                        print("%-8s %s  sender %s  %.1f %s  %.0f seconds old" %
                              (SITES.get(sensor,"Other"),sensor,addr[0],temp,"C" if METRIC else "F",age),flush=True)
            except socket.timeout:
                break
            except (KeyError,TypeError,ValueError,IndexError,OverflowError,RecursionError):
                continue
    print("\nBroadcasts by sender, hub and device")
    for (ip,hub,sensor),counts in sorted(rows.items()):
        print(ip, hub, sensor if sensor!=hub else "(hub)", " ".join("%s=%d"%item for item in sorted(counts.items())))
    for sensor,site in SITES.items():
        n=sum(counts["obs_st"] for (_,_,sid),counts in rows.items() if sid==sensor)
        print("%s (%s) received %d obs_st packet(s)" % (site,sensor,n))
    print("This checks limited broadcasts only. An absent sensor can be offline or on another network path.")

if __name__=="__main__":
    try:
        main(135)
    except KeyboardInterrupt:
        print("Stopped.")
