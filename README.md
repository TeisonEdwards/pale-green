# pale-green

Escape room controller: NFC readers (ESP32 + RC522) send tag scans over Wi-Fi via MQTT to a hub computer.

## Layout

- `escape_reader/` — ESP32 sketch. Settings in `config.h`; Wi-Fi in `secrets.h` (copy from `secrets.example.h`, not committed).
- `hub/mosquitto.conf` — MQTT broker config (same on macOS, Linux, Raspberry Pi).
- `mf-rc522_rfid/` — original Elegoo example and library zip, kept for reference.

## Start everything at once

```bash
./start.sh
```

Starts the broker (if it isn't already running), the game-master page at http://localhost:8080 (opens in your browser), and the hub in that window. Keeps the Mac awake while running. Ctrl+C stops everything it started. Logs for the broker and page go to `logs/`.

The sections below are for running the parts one at a time.

## Run the broker

```bash
mosquitto -c hub/mosquitto.conf -v
```

(On macOS with Homebrew, `mosquitto` lives in `/opt/homebrew/sbin`.)

## Watch messages

```bash
mosquitto_sub -h localhost -t 'escape/#' -v
```

## Run the hub (Python)

First time only:

```bash
cd hub && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
```

Then, from `hub/`:

```bash
.venv/bin/python hub.py
```

- Puzzles live in the ROOM SETUP section of `hub/hub.py`.
- Tag names live in `hub/tags.json` (unknown tags are printed with their ID).
- Commands: `mosquitto_pub -h localhost -t escape/hub/cmd -m reset` (or `status`).

## Sounds and images

Put files for the game-master page in `hub/static/`; `hub/static/sounds/x.wav` is served at `/static/sounds/x.wav`. The `SOUNDS` list in `hub/gm.html` sets what plays when a tag is placed or removed. Every device with the page open plays the sounds itself; browsers need one click or tap on the page first.

## Topics

| Topic | Payload |
| --- | --- |
| `escape/reader/<id>/status` | `online` / `offline` (retained) |
| `escape/reader/<id>/tag` | UID of tag placed, e.g. `0402F21E5F6180` |
| `escape/reader/<id>/removed` | UID of tag taken away |
| `escape/reader/<id>/current` | UID on the reader now, or `none` (retained) |
| `escape/hub/status` | `online` / `offline` (retained) |
| `escape/hub/state` | Full room state as JSON (retained); read by the game-master page and by the hub after a restart |
| `escape/hub/cmd` | `reset`, `status`, `solve <puzzle>`, `unsolve <puzzle>` |

## Moving the hub to another computer / network

1. Install Mosquitto there (`sudo apt install mosquitto mosquitto-clients` on Linux/Pi) and run it with `hub/mosquitto.conf`.
2. In `escape_reader/config.h`, set `MQTT_HOST` to `<that-computer-name>.local`.
3. In `escape_reader/secrets.h`, set the new Wi-Fi name and password. Re-upload.
