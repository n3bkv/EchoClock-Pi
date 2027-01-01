# EchoClock-Pi

![Echo Clock showing today's forecast with simulated weather readings](docs/forecast.png)

Turn an **Echo Show into a full-screen bedside clock** with local weather, served by a Raspberry Pi on your own network. The large digits dim to warm amber at night. Weather comes from Open-Meteo or from your own Tempest station.

**Version 1.4.0** · Raspberry Pi OS · Python 3.8 or later · No extra packages · [MIT license](LICENSE)

[Download the source ZIP](https://github.com/n3bkv/EchoClock-Pi/archive/refs/heads/main.zip) · [Releases](https://github.com/n3bkv/EchoClock-Pi/releases) · [Report an issue](https://github.com/n3bkv/EchoClock-Pi/issues)

The Pi hosts a small web page and the Show opens it in the Silk browser. No Alexa skill, account or API key is needed. The layout was designed for the Echo Show 5 and scales to other screens.

## Features

- Large clock and date with 12 or 24 hour time
- Automatic day and night colors on a schedule you set
- Temperature, sky conditions, wind and rain
- Forecast high, low and chance of rain, with a note on freezing nights
- Lightning distance and wind gusts from a Tempest station
- US or metric units, with wind in mph, km/h, m/s or knots
- Optional live readings from a Tempest station over local UDP, with no Tempest login
- Station selection by **ST-** serial number, even when several hubs share the network
- Optional Node-RED relay
- Silent audio loop that helps keep Silk open
- Optional systemd service that starts with the Pi

## Requirements

- A Raspberry Pi with a fixed IP address or DHCP reservation
- An Echo Show with the Silk browser, able to reach the Pi over the network
- Internet access on the Pi for Open-Meteo weather
- Optional: a Tempest hub on the same broadcast network as the Pi

## Quick start

Run these steps on the Pi.

1. Get the files and create your settings.

   ```bash
   git clone https://github.com/n3bkv/EchoClock-Pi.git
   cd EchoClock-Pi
   cp settings.example.json settings.json
   hostname -I
   nano settings.json
   ```

2. Set `listen` to the Pi's address from `hostname -I`. Set `place`, `time_zone`, `latitude` and `longitude` for your location. For Celsius and other metric readings, set `units` to `metric`. See [Settings](#settings) for the rest.
3. Start a trial.

   ```bash
   python3 -Bu source/clock.py
   ```

4. On the Show, say “Alexa, open Silk.” Enter the full address printed by the Pi, including `http://` and the port. For example, `http://192.168.1.50:8787/`.
5. Bookmark the page and tap **Start clock**. This requests full screen and starts the silent loop.

Press **Control-C** on the Pi to stop the trial.

**Just want a look?** Run `python3 source/clock.py --preview` on any Mac or Linux computer and open `http://127.0.0.1:8787/`. Preview skips the Tempest receiver.

## Start at boot

Once the trial works, stop it and run the installer from the project folder on the Pi.

```bash
sudo bash install.sh
```

This copies the files to `/opt/echo-clock`, keeps your settings in `/etc/echo-clock.json` and enables a restricted systemd service named `echo-clock`. After the Show itself restarts, open the bookmark in Silk again.

| Task | Command |
| --- | --- |
| Check the service | `systemctl status echo-clock --no-pager` |
| View recent logs | `sudo journalctl -u echo-clock -n 25 --no-pager` |
| Edit settings | `sudo nano /etc/echo-clock.json` |
| Apply new settings | `sudo systemctl restart echo-clock` |

## Settings

Edit `settings.json` before a trial or first install. Once the service is installed, edit `/etc/echo-clock.json`.

| Setting | What it does |
| --- | --- |
| `listen` | Private IPv4 address of your Pi |
| `port` | Web port from 1024 to 65535. The default is 8787. |
| `place` | Location name shown on the clock |
| `time_zone` | Name such as `America/New_York` or `Europe/London` |
| `latitude`, `longitude` | Decimal coordinates for Open-Meteo. Approximate values are fine. |
| `units` | `us` for °F and inches or `metric` for °C and millimeters |
| `wind_unit` | `auto`, `mph`, `km/h`, `m/s` or `kt`. Auto uses mph with US units and km/h with metric. |
| `forecast` | `true` to show the forecast when it is dry. Needs `open_meteo`. |
| `lightning` | `true` to show recent lightning from your Tempest |
| `gusts` | `true` to show wind gusts from your Tempest |
| `night_start`, `night_end` | Night hours as whole numbers from 0 to 23 |
| `open_meteo` | `true` for regional weather. `false` for local station data only. |
| `tempest_udp` | `true` to listen for a Tempest station |
| `tempest_serial` | Serial of your outdoor sensor, beginning with `ST-` |
| `tempest_mode` | `auto` for hub broadcasts or `relay` for Node-RED |
| `tempest_names` | Optional labels for other sensors, such as `{"ST-00000022": "Cabin"}` |

### Units

US units are the default. For a metric display, change these two lines and restart the clock.

```json
"units": "metric",
"wind_unit": "auto",
```

| Reading | `us` | `metric` |
| --- | --- | --- |
| Temperature | °F | °C |
| Rain total | in | mm |
| Rain rate | in/hr | mm/hr |
| Wind with `auto` | mph | km/h |

Wind can be set separately. For example, use `metric` with `mph` for °C, millimeters and miles per hour. The `/status` page always reports °F, mph and inches.

## Using the clock

<img align="right" width="380" src="docs/bedtime.png" alt="Echo Clock in night mode showing tomorrow's forecast in dim amber">

Tap the large time to open the settings panel. Choose **Auto**, **Day** or **Night**, switch between 12 and 24 hour time or turn the silent loop on and off. These choices are remembered in that browser.

Auto mode dims the page during your night hours. The Show still controls its own backlight.

The footer names the active weather source. The settings panel shows the selected sensor and the age of its latest report.

<br clear="right">

## Forecast, lightning and gusts

These are on by default. Set `forecast`, `lightning` or `gusts` to `false` to turn one off.

**Forecast.** When it's dry, the line under the weather shows today's high, low and chance of rain. At 6 PM it changes to tomorrow. If the temperature is expected to reach freezing before 9 AM, the evening and overnight display shows **Tonight** with the low instead. The chance of rain for today covers the hours still ahead. Forecasts come from Open-Meteo and need `open_meteo` set to `true`.

When it rains, the rain line returns. It stays until your Tempest has been dry for 30 minutes.

![Echo Clock showing lightning distance, wind gusts and rain with simulated readings](docs/storm.png)

**Lightning.** When your Tempest detects a strike, its distance replaces the sky conditions. The clock shows the nearest strike of the last 15 minutes and clears 15 minutes after the last one. **This is for information only. Do not rely on it for safety.**

**Gusts.** The strongest gust of the last 10 minutes appears when it is at least 5 mph above the current wind.

## Add a Tempest station

1. Find the outdoor sensor's **ST-** serial in the Tempest app. To list the sensors your Pi can hear, run this from the project folder. It takes 135 seconds.

   ```bash
   python3 -Bu check_stations.py
   ```

2. Set `tempest_udp` to `true` and `tempest_serial` to your sensor.
3. Restart the clock and allow two minutes. The footer changes to **Tempest UDP** after the first full report.

Only the selected sensor is displayed. If its reports stop for five minutes, the clock falls back to Open-Meteo when enabled.

### Reading the rain line

The rain line appears when it's raining or when the forecast is off or unavailable. In dry weather, tap the time to see the rain total in the settings panel.

- **Rain rate** projects the last minute of rain to an hourly rate. It can jump quickly.
- **Since** totals the reports received in this session. It resets at local midnight or when the clock restarts. An asterisk marks missing minutes.
- **Est. rain** is Open-Meteo's modeled amount, shown when no station reading is available.

Totals use raw UDP reports and can differ from the corrected totals in the Tempest app.

### Share data with Node-RED

In `auto` mode the clock can usually share UDP 50222 with other listeners on the Pi. If another program needs exclusive access, use the relay.

1. Set `tempest_mode` to `relay` and restart the clock.
2. In Node-RED, choose **Menu → Import** and select [Node-RED-Tempest-relay.json](examples/Node-RED-Tempest-relay.json). Import it into the flow that already receives Tempest data.
3. Wire the output of your existing Tempest UDP input to **Copy Tempest observations for clock**. Leave the original wires in place, then deploy.

If you imported the relay before version 1.4.0, import it again to see lightning as it happens. The older flow still works, with lightning updated once a minute.

The footer changes to **Tempest via Node-RED**. The relay sends to `127.0.0.1` on UDP 50223, so Node-RED must run on the same Pi. A container needs host networking.

## Troubleshooting

| What you see | What to check |
| --- | --- |
| Could not open the address | Run `hostname -I` and confirm `listen` matches. Run `ss -ltn` to see if another program uses the port. |
| Page opens on a computer but not the Show | Check guest Wi-Fi isolation, access point isolation and VLAN rules between the Show and the Pi. |
| Weather unavailable | Check the Pi's internet access and clock. Open `/status` on the clock's address for details. |
| Tempest never appears | Run `check_stations.py`. Confirm the serial and that the hub and Pi share a broadcast network. |
| No forecast | Set `forecast` and `open_meteo` to `true`. The rain line replaces the forecast during rain and for 30 minutes afterward. |
| Stale or future observation | Correct the date and time on the Pi. |
| Silk closes or ads return | Tap the time and confirm **Silent loop playing**. The loop is a best-effort workaround. Amazon controls when Silk closes. |
| Doorbell alerts change | Turn the loop off and test again. If needed, close Silk and compare. |

## Privacy and security

- The clock serves plain HTTP without a login. It accepts private IPv4 clients only. **Keep it on your LAN and do not port-forward it.**
- Anyone on that network can open `/status`, which includes your location name and station serials. Redact them before sharing logs or screenshots.
- The Pi sends your configured coordinates to Open-Meteo every 15 minutes. No station data is sent. Set `open_meteo` to `false` to stop these requests.

## Update or remove

The installer does not overwrite an existing service. Remove the old files first. Your settings in `/etc/echo-clock.json` are kept.

```bash
sudo systemctl disable --now echo-clock
sudo rm -f /etc/systemd/system/echo-clock.service
sudo systemctl daemon-reload
sudo rm -rf /opt/echo-clock
```

To update, run `git pull` in the project folder and then `sudo bash install.sh`. Reload the page in Silk afterward. To remove everything, also delete `/etc/echo-clock.json` and the project folder.

## Developer checks

The tests use Python's standard library and made-up sensors. They cover settings, units, station isolation, rain totals, forecasts, lightning, gusts, the web server and the relay port.

```bash
python3 -B tests/check.py
```

[Tempest UDP reference](https://weatherflow.github.io/Tempest/api/udp/v171/) · [Open-Meteo](https://open-meteo.com/)

Weather data by [Open-Meteo](https://open-meteo.com/) under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Values are rounded and weather codes are shown as short labels. The free API is for noncommercial use.

EchoClock-Pi is an independent project unaffiliated with Amazon, Ring, WeatherFlow, Tempest or Open-Meteo.

## License

MIT. See [LICENSE](LICENSE).

## Support This Project

If you find this useful, star ⭐ the repo! It helps others discover it.

---

## More Info

Blog: [https://hamradiohacks.blogspot.com](https://hamradiohacks.blogspot.com)

GitHub: [https://github.com/n3bkv](https://github.com/n3bkv)
