"""Escape room hub.

Listens to the NFC readers over MQTT, keeps track of which prop is sitting on
which reader, and fires actions when a puzzle is solved.

Run:   .venv/bin/python hub.py            (broker on this computer)
       .venv/bin/python hub.py otherhost  (broker somewhere else)
Or start everything at once with ../start.sh

Edit the ROOM SETUP section below to add puzzles. Give tags friendly names
in tags.json (unknown tags are printed with their ID so you can copy it in).

The hub publishes its whole state as JSON on escape/hub/state (retained), so
the game-master page always sees the latest picture, and a hub that restarts
mid-game picks up where it left off.

Commands (send to escape/hub/cmd): reset, status, solve <puzzle>, unsolve <puzzle>
"""

import json
import os
import sys
import time
from collections import deque
from pathlib import Path

import paho.mqtt.client as mqtt

HERE = Path(__file__).parent

# ============================ ROOM SETUP ============================

# A puzzle is solved when every reader listed in "needs" holds the named prop.
# "on_solve" / "on_unsolve" are MQTT messages to send: (topic, payload).
# Nothing listens to escape/light/... yet; these are placeholders for your
# future light and prop controllers.
PUZZLES = [
    {
        "name": "altar",
        "needs": {"reader1": "skull"},
        "on_solve": [("escape/light/1", "on")],
        "on_unsolve": [("escape/light/1", "off")],
    },
]

# ====================================================================

STATE_TOPIC = "escape/hub/state"
HUB_STATUS_TOPIC = "escape/hub/status"
LOG_LINES_KEPT = 50
MQTT_PORT = int(os.environ.get("MQTT_PORT", 1883))


def load_tag_names():
    path = HERE / "tags.json"
    if path.exists():
        return json.loads(path.read_text())
    return {}


class Hub:
    def __init__(self, broker_host):
        self.broker_host = broker_host
        self.tag_names = load_tag_names()
        self.readers = {}      # reader id -> {"online": bool, "uid": str or None}
        self.solved = set()    # puzzles currently solved
        self.forced = set()    # puzzles the game master marked solved by hand
        self.log_lines = deque(maxlen=LOG_LINES_KEPT)
        self.started = time.time()
        self.restored = False

        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="escape-hub")
        self.client.on_connect = self.on_connect
        self.client.on_disconnect = self.on_disconnect
        self.client.on_message = self.on_message
        # If the hub disappears, the broker tells everyone it is offline.
        self.client.will_set(HUB_STATUS_TOPIC, "offline", qos=1, retain=True)

    # ---------- MQTT ----------

    def run(self):
        self.log(f"Connecting to broker at {self.broker_host}...")
        self.client.connect(self.broker_host, MQTT_PORT)
        self.client.loop_forever()  # reconnects automatically if the broker restarts

    def on_connect(self, client, userdata, flags, reason_code, properties):
        self.log(f"Connected ({reason_code}). Waiting for tags. Ctrl+C to stop.")
        client.publish(HUB_STATUS_TOPIC, "online", qos=1, retain=True)
        # Subscribe to our own saved state FIRST: the broker sends retained
        # messages in subscription order, so the saved state arrives before
        # the readers' current tags and nothing gets re-triggered.
        client.subscribe(STATE_TOPIC)
        client.subscribe("escape/reader/+/+")
        client.subscribe("escape/hub/cmd")

    def on_disconnect(self, client, userdata, flags, reason_code, properties):
        self.log(f"Disconnected from broker ({reason_code}), retrying...")
        self.log("   If this keeps repeating, another copy of hub.py is probably running. Close it.")

    def on_message(self, client, userdata, msg):
        payload = msg.payload.decode(errors="replace")
        parts = msg.topic.split("/")

        if msg.topic == STATE_TOPIC:
            if msg.retain:
                self.restore(payload)
        elif msg.topic == "escape/hub/cmd":
            self.command(payload.strip())
        elif len(parts) == 4 and parts[1] == "reader":
            reader, event = parts[2], parts[3]
            if event == "tag":
                self.tag_placed(reader, payload)
            elif event == "removed":
                self.tag_removed(reader, payload)
            elif event == "current":
                if payload in ("", "none"):
                    self.tag_removed(reader, None)
                else:
                    self.tag_placed(reader, payload)
            elif event == "status":
                self.reader_status(reader, payload == "online")

    def send(self, topic, payload):
        self.log(f"   -> {topic} {payload}")
        self.client.publish(topic, payload)

    # ---------- State ----------

    def restore(self, payload):
        """Reload solved puzzles from the last state we published (after a restart)."""
        if self.restored:
            return  # a reconnect, not a restart: our memory is already up to date
        self.restored = True
        try:
            saved = json.loads(payload)
        except ValueError:
            return
        known = {p["name"] for p in PUZZLES}
        self.solved = {p["name"] for p in saved.get("puzzles", []) if p.get("solved")} & known
        self.forced = {p["name"] for p in saved.get("puzzles", []) if p.get("forced")} & known
        # Put the previous run's log before this run's first lines.
        old = [line for line in saved.get("log", []) if line not in self.log_lines]
        self.log_lines = deque(old + list(self.log_lines), maxlen=LOG_LINES_KEPT)
        if self.solved:
            self.log(f"Restored from last run. Solved: {', '.join(sorted(self.solved))}")

    def publish_state(self):
        state = {
            "updated": time.time(),
            "hub_started": self.started,
            "readers": {
                rid: {
                    "online": r["online"],
                    "uid": r["uid"],
                    "prop": self.name_of(r["uid"]) if r["uid"] else None,
                }
                for rid, r in sorted(self.readers.items())
            },
            "puzzles": [
                {
                    "name": p["name"],
                    "needs": p["needs"],
                    "solved": p["name"] in self.solved,
                    "forced": p["name"] in self.forced,
                }
                for p in PUZZLES
            ],
            "log": list(self.log_lines),
        }
        self.client.publish(STATE_TOPIC, json.dumps(state), qos=1, retain=True)

    def reader(self, rid):
        return self.readers.setdefault(rid, {"online": False, "uid": None})

    # ---------- Game logic ----------

    def name_of(self, uid):
        name = self.tag_names.get(uid)
        if name is None:
            self.tag_names = load_tag_names()  # pick up edits without restarting
            name = self.tag_names.get(uid)
        return name

    def reader_status(self, rid, online):
        r = self.reader(rid)
        if r["online"] != online:
            r["online"] = online
            self.log(f"[{rid}] is {'online' if online else 'OFFLINE'}")
            self.publish_state()

    def tag_placed(self, rid, uid):
        r = self.reader(rid)
        if r["uid"] == uid:
            return  # already knew (tag and current both report the same thing)
        r["uid"] = uid
        name = self.name_of(uid)
        if name:
            self.log(f"[{rid}] {name} placed")
        else:
            self.log(f"[{rid}] UNKNOWN tag {uid}  (add it to tags.json to name it)")
        self.check_puzzles()

    def tag_removed(self, rid, uid):
        r = self.reader(rid)
        if r["uid"] is None:
            return
        self.log(f"[{rid}] {self.name_of(r['uid']) or r['uid']} removed")
        r["uid"] = None
        self.check_puzzles()

    def prop_on(self, rid):
        uid = self.readers.get(rid, {}).get("uid")
        return (self.name_of(uid) or uid) if uid else None

    def check_puzzles(self):
        for puzzle in PUZZLES:
            name = puzzle["name"]
            is_solved = name in self.forced or all(
                self.prop_on(r) == prop for r, prop in puzzle["needs"].items()
            )
            if is_solved and name not in self.solved:
                self.solved.add(name)
                self.log(f"*** PUZZLE SOLVED: {name} ***")
                self.send(f"escape/hub/puzzle/{name}", "solved")
                for topic, payload in puzzle.get("on_solve", []):
                    self.send(topic, payload)
            elif not is_solved and name in self.solved:
                self.solved.discard(name)
                self.log(f"Puzzle no longer solved: {name}")
                self.send(f"escape/hub/puzzle/{name}", "unsolved")
                for topic, payload in puzzle.get("on_unsolve", []):
                    self.send(topic, payload)
        self.publish_state()

    def command(self, cmd):
        word, _, arg = cmd.partition(" ")
        names = {p["name"] for p in PUZZLES}
        if word == "reset":
            self.log("RESET: clearing solved puzzles")
            for puzzle in PUZZLES:
                for topic, payload in puzzle.get("on_unsolve", []):
                    self.send(topic, payload)
            self.solved.clear()
            self.forced.clear()
            self.check_puzzles()  # props still in place count again
        elif word == "solve" and arg in names:
            self.log(f"Game master solved: {arg}")
            self.forced.add(arg)
            self.check_puzzles()
        elif word == "unsolve" and arg in names:
            self.log(f"Game master unsolved: {arg}")
            self.forced.discard(arg)
            self.check_puzzles()
        elif word == "status":
            on = {rid: self.prop_on(rid) for rid in self.readers}
            self.log(f"On readers: {on or 'nothing'}")
            self.log(f"Solved: {sorted(self.solved) or 'none'}")
            self.publish_state()
        else:
            self.log(f"Unknown command: {cmd}")
            self.publish_state()

    def log(self, text):
        line = f"{time.strftime('%H:%M:%S')} {text}"
        print(line, flush=True)
        self.log_lines.append(line)


if __name__ == "__main__":
    host = sys.argv[1] if len(sys.argv) > 1 else "localhost"
    hub = Hub(host)
    try:
        hub.run()
    except KeyboardInterrupt:
        # No clean disconnect on purpose: the broker then sends our "offline"
        # last-will message, so the game-master page shows the hub as stopped.
        print("Hub stopped.")
    except ConnectionRefusedError:
        print(f"Could not reach the broker at {host}. Is mosquitto running?")
