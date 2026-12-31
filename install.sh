#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
if (( EUID != 0 )); then echo "Run sudo bash install.sh on the Pi."; exit 1; fi
if [[ ! -d /run/systemd/system || ! -x /usr/bin/python3 ]]; then
  echo "The boot service needs Raspberry Pi OS with systemd and /usr/bin/python3."
  exit 1
fi
dest=/opt/echo-clock
unit=/etc/systemd/system/echo-clock.service
conf=/etc/echo-clock.json
if [[ -e "$dest" || -L "$dest" || -e "$unit" || -L "$unit" ]] || systemctl cat echo-clock.service >/dev/null 2>&1; then
   echo "Existing service or directory detected. No files changed. See README.md for removal and updates."
   exit 1
fi
if [[ -L "$conf" || -e "$conf" && ! -f "$conf" ]]; then echo "Cannot use $conf."; exit 1; fi
check=settings.json
if [[ -f "$conf" ]]; then check="$conf"; echo "Keeping $conf."; fi
if [[ ! -f "$check" ]]; then
  echo "Copy settings.example.json to settings.json, edit it and run this again."
  exit 1
fi
# Check that the requested IP and port are free before making persistent changes.
addr=$(/usr/bin/python3 -B - "$check" <<'PY'
import sys
sys.path.insert(0,"source")
import clock
try:
    c=clock.load_config(sys.argv[1])
except KeyError as e:
    raise SystemExit("Missing setting %s in %s" % (e, sys.argv[1]))
except (TypeError,ValueError) as e:
    raise SystemExit("Check %s. %s" % (sys.argv[1], e))
try:
    with clock.make_server(c) as s:
        print("http://%s:%s/" % s.server_address)
except OSError as e:
    raise SystemExit("Cannot bind to the configured address. Stop any trial and check the Pi IP and port. " + str(e))
PY
)
install -d -m 0755 "$dest"
install -m 0644 source/{clock.py,clock.css,clock.js,index.html,silence.mp3} "$dest/"
if [[ ! -e "$conf" ]]; then install -m 0644 settings.json "$conf"; fi
install -m 0644 echo-clock.service "$unit"
systemctl daemon-reload
systemctl enable --now echo-clock.service
/usr/bin/python3 - "$addr" <<'PY'
import time, sys, urllib.request, json
opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
for _ in range(15):
    try:
        with opener.open(sys.argv[1]+"status",timeout=2) as response:
            if json.load(response)["version"]:
                print("Echo Clock service is ready. Open " + sys.argv[1] + " in Silk.")
                break
    except (OSError,ValueError,KeyError):
        pass
    time.sleep(1)
else:
    raise SystemExit("Service not responding. On the Pi, check sudo journalctl -u echo-clock -n 25")
PY
