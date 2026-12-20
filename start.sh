#!/usr/bin/env bash
# Starts the whole escape room: MQTT broker, game-master page, and hub.
#
#   ./start.sh
#
# The hub's log shows in this window. Press Ctrl+C to stop everything this
# script started. On a Mac, the computer is kept awake while it runs (closing
# the lid still sleeps it). Background logs go to logs/.

set -u
cd "$(dirname "$0")"
ROOT="$(pwd)"
mkdir -p logs
PIDS=()

port_open() { (echo > "/dev/tcp/127.0.0.1/$1") 2>/dev/null; }

cleanup() {
  [ ${#PIDS[@]} -eq 0 ] && return
  echo
  echo "Stopping..."
  for pid in "${PIDS[@]}"; do kill "$pid" 2>/dev/null; done
  wait 2>/dev/null
  echo "Stopped."
}
trap cleanup EXIT
trap 'exit 0' INT TERM

# --- Python environment (first run only) ---
if [ ! -x hub/.venv/bin/python ]; then
  echo "Setting up Python environment (first run only)..."
  python3 -m venv hub/.venv && hub/.venv/bin/pip install -q -r hub/requirements.txt || exit 1
fi
PY="$ROOT/hub/.venv/bin/python"

# --- Refuse to start a second hub ---
if pgrep -f "hub.py" > /dev/null; then
  echo "A hub is already running (maybe in another terminal window). Close it first."
  exit 1
fi

# --- MQTT broker ---
if port_open 1883; then
  echo "Broker: already running, using it."
  # (On Linux the system mosquitto service may only listen to this computer;
  #  stop it with 'sudo systemctl disable --now mosquitto' so this script runs ours.)
else
  MOSQ="$(command -v mosquitto)"
  for c in /opt/homebrew/sbin/mosquitto /usr/local/sbin/mosquitto /usr/sbin/mosquitto; do
    [ -z "$MOSQ" ] && [ -x "$c" ] && MOSQ="$c"
  done
  if [ -z "$MOSQ" ]; then echo "Mosquitto is not installed."; exit 1; fi
  "$MOSQ" -c hub/mosquitto.conf -v > logs/mosquitto.log 2>&1 &
  PIDS+=($!)
  for _ in 1 2 3 4 5 6 7 8 9 10; do port_open 1883 && break; sleep 0.3; done
  if port_open 1883; then echo "Broker: started (log: logs/mosquitto.log)"
  else echo "Broker failed to start, see logs/mosquitto.log"; exit 1; fi
fi

# --- Game-master page ---
if port_open 8080; then
  echo "Port 8080 is busy, so the game-master page is probably already running."
else
  (cd hub && exec "$PY" gm_server.py) > logs/gm_server.log 2>&1 &
  PIDS+=($!)
  for _ in 1 2 3 4 5 6 7 8 9 10; do port_open 8080 && break; sleep 0.3; done
  echo "Game-master page: http://localhost:8080  (other devices: http://$(hostname -s).local:8080)"
  if command -v open > /dev/null; then open http://localhost:8080
  elif command -v xdg-open > /dev/null; then xdg-open http://localhost:8080 > /dev/null 2>&1
  fi
fi

# --- Keep the Mac awake while this runs ---
if command -v caffeinate > /dev/null; then
  caffeinate -i -w $$ &
  PIDS+=($!)
fi

# --- Hub (in this window) ---
echo "Starting hub. Press Ctrl+C to stop everything."
echo
(cd hub && exec "$PY" hub.py) &
HUB=$!
PIDS+=($HUB)
wait $HUB
