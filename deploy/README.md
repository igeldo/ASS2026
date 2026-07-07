# Deploying to the Raspberry Pi (live mode)

This guide brings the assistant up on a Raspberry Pi 4 with a real BME680 and camera. Develop and
test off-Pi first (demo mode, see the top-level README); deploy here when the code is green.

> **Status:** brought up and verified on real hardware — BME680 on I²C, a USB camera, the trained
> model doing live inference, and the REST API serving `sun` / `environment` / `sky` /
> `recommendation`. Remaining work is field tuning (see *Sun glare* below), not bring-up.

**Reaching the Pi is your business.** These steps assume you can already open an SSH session to the
Pi and reach its API port from wherever you run `curl` — over Wi-Fi, wired Ethernet, or anything
else. How you get there (headless Wi-Fi setup, a USB-gadget cable, a monitor and keyboard) is up to
you and your Pi; it does not change anything below.

## 1. Hardware
| Part | Notes |
|---|---|
| Raspberry Pi 4 (4 GB) | Current Raspberry Pi OS, 64-bit (ships Python 3.13 at time of writing). |
| Bosch BME680 | Adafruit 3660 breakout, wired to the I²C pins (below). |
| Camera | A USB webcam (the project's Logitech C270) **or** a Pi Camera Module (CSI ribbon). |
| 4× jumper wires | BME680 → GPIO header. |
| Official 5 V / 3 A USB-C supply | An underpowered supply with a camera attached causes instability. |

Mount the camera **fixed and aimed at the sun's arc** — a moving or obstructed view defeats the sky
classifier. Wire the BME680 to the 40-pin GPIO header (the breakout's labels are SPI-style, so note
`SDI`→SDA and `SCK`→SCL):

| BME680 pin | → Pi header pin |
|---|---|
| VIN | pin 1 (3V3) |
| GND | pin 6 (GND) |
| SDI | pin 3 (GPIO 2 / SDA) |
| SCK | pin 5 (GPIO 3 / SCL) |

## 2. Enable the buses
Use `raspi-config` — it both enables the I²C controller *and* loads the `i2c-dev` module that
creates `/dev/i2c-1` (a bare `dtparam=i2c_arm=on` enables the bus but not the device node):
```bash
sudo raspi-config nonint do_i2c 0     # enable I2C
# only if you use the CSI camera module (not needed for a USB webcam):
# sudo raspi-config nonint do_camera 0
sudo reboot
```
After the reboot, confirm the hardware is visible:
```bash
i2cdetect -y 1        # BME680 should appear at 0x76 or 0x77   (sudo apt install i2c-tools)
ls /dev/video*        # a USB webcam shows up as /dev/video0 (and maybe video1 — use the lowest)
```

## 3. Get the code and install dependencies
First get the project onto the Pi — whatever suits how you reach it: `git clone <your-repo>` if the
Pi has internet, or copy it from your machine with `rsync` (see §9 for a ready-made command) or
`scp`. The rest of this guide assumes it lives in `~/solar-orientation-assistant`.

Then install its dependencies (this step needs internet — Wi-Fi is fine; nothing after it does):
```bash
# Build tools — the Adafruit BME680 driver pulls in RPi.GPIO, which compiles from source:
sudo apt install -y python3-dev build-essential i2c-tools

cd ~/solar-orientation-assistant
python3 -m venv .venv
.venv/bin/pip install -e ".[pi]"            # runtime: TFLite (LiteRT), numpy, BME680, OpenCV
```
Notes:
- The `pi` extra installs **`ai-edge-litert`**, the TFLite runtime with wheels for current Python
  (3.12+). On an *older* Pi OS you may install `tflite-runtime` instead — the app auto-detects
  whichever runtime is present.
- OpenCV (`opencv-python-headless`) drives a USB webcam (`source = "usb"`). For a CSI camera module
  (`source = "csi"`) also install picamera2 — best via apt: `sudo apt install -y python3-picamera2`.
- The committed `model.tflite` + `labels.txt` are used as-is.

## 4. Configure
```bash
cp config.example.toml config.toml
```
Edit `config.toml`:
- `mode = "live"` (top-level key).
- `[location]` — your real latitude/longitude.
- `[panel]` — the panel's fixed azimuth and tilt limits.
- `[camera] enabled = true` — the explicit consent to open the camera (live mode refuses to start
  without it), plus `source` (`"usb"` or `"csi"`) and `device` (the `/dev/video<N>` index).
- `[api] host` — **which interface the API listens on.** `"0.0.0.0"` = every interface, so it is
  reachable from any network the Pi is on (simplest, but exposed to that whole network). To restrict
  it, bind a single address — e.g. the Pi's Wi-Fi IP, or a point-to-point link address — and only
  that path can reach the API. Pick the port with `[api] port`.
- `[model] path` — leave as `model.tflite` unless you moved it.

## 5. Set the correct time
The sun-angle math is driven entirely by the system clock, so a wrong clock produces a wrong (often
"sun below the horizon, panel parked") recommendation. A Pi 4 has no battery-backed clock: with
internet it sets the time itself (NTP), but a Pi that boots offline comes up with a stale time. If
in doubt, set it once after boot from a machine that knows the time:
```bash
ssh <pi> "sudo date -u -s '$(date -u '+%Y-%m-%d %H:%M:%S')'"
```
Check with `ssh <pi> date -u` (should match real UTC). For a device that is often offline, add a
hardware RTC module.

## 6. Run as a service
```bash
sudo cp deploy/solar.service /etc/systemd/system/solar.service
sudo systemctl daemon-reload
sudo systemctl enable --now solar.service   # start now + on every boot
journalctl -u solar.service -f              # follow the logs
```
`solar.service` assumes user `pi` and `/home/pi/solar-orientation-assistant`. If your username or
path differ, adjust `User=` and the paths in the unit first (or `sudo sed -i` them).

## 7. Verify
Replace `<pi>` with however you reach the Pi (hostname or IP) and `8000` with your port:
```bash
curl http://<pi>:8000/api/health           # {"status":"ok"}
curl http://<pi>:8000/api/status            # per-source freshness + failure counts
curl http://<pi>:8000/api/recommendation
```
`GET /api/status` is the first thing to check: each source should read `ok`. If `environment` is
`unavailable`, re-check I²C wiring and `i2cdetect`; if `sky` is `unavailable`, check the camera and
that a TFLite runtime is installed.

## 8. Watching it run
The API returns the *last cached sample* (the sampler refreshes the BME680 ~every 5 s and the
camera+ML ~every 60 s), so a plain poll loop shows the system live. `measured_at` tells you whether
a value is actually fresh or just the last throttled sample. Pipe through `python3 -m json.tool`
to pretty-print; stop with Ctrl-C:
```bash
while true; do
  clear
  echo "=== ENVIRONMENT ($(date +%H:%M:%S)) ==="   # temp/pressure/gas — moves every ~5 s
  curl -s -m 5 http://<pi>:8000/api/environment | python3 -m json.tool
  echo "=== SKY ==="                                # camera + ML — updates every ~60 s
  curl -s -m 5 http://<pi>:8000/api/sky | python3 -m json.tool
  echo "=== RISK ==="                               # needs ~30 min of history to leave "unknown"
  curl -s -m 5 http://<pi>:8000/api/risk | python3 -m json.tool
  echo "=== RECOMMENDATION ==="
  curl -s -m 5 http://<pi>:8000/api/recommendation | python3 -m json.tool
  sleep 3
done
```
To skip the ~60 s wait after re-aiming the camera, force a fresh cycle:
`curl -s -X POST http://<pi>:8000/api/refresh`. FastAPI also serves interactive docs at
`http://<pi>:8000/docs`.

## 9. Redeploying after code changes
The install is *editable* (`pip install -e`), so code changes need no reinstall — copy the files
across and restart the service. For example, from your machine (`git pull` on the Pi or `scp` work
just as well); the excludes keep local-only and bulky paths off the Pi:
```bash
rsync -a --delete \
  --exclude .git --exclude .venv --exclude __pycache__ \
  --exclude '*.egg-info' --exclude config.toml --exclude training \
  ./ <pi>:~/solar-orientation-assistant/
ssh <pi> 'sudo systemctl restart solar.service'
```
`--exclude config.toml` matters: your live config lives only on the Pi, so `--delete` must not wipe
it. Only a change to the dependencies in `pyproject.toml` needs the install step (§3) again.

## Notes
- State is in RAM only (§14): after a restart, risk returns to a valid level after ~30 min and the
  3-hour pressure window is full after 3 h.
- **Sun glare:** the model is trained with class-neutral synthetic-sun augmentation and probed for
  it (see `training/README.md`: clear+sun flip rate 89% → 3.8%). Still verify against the real
  camera in the field — the synthetic sun is a model of the real one. If glare problems remain,
  camera exposure control is the physical fix.
- **Camera consent & privacy:** a camera is opened only with `[camera] enabled = true` — an explicit
  choice, because with OpenCV installed this works on any machine, not just a Pi. Frames are never
  written to disk; the state holds classification results only (§14).
- `POST /api/demo/scenario` does **not** exist in live mode by design (§8) — we never inject fake
  readings into a live advisory.
