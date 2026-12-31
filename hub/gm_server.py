"""Game-master web page server.

A separate program from the hub: it only watches the hub's state over MQTT
and passes button presses back as commands. If this (or the browser) crashes,
the room keeps running.

Run:   .venv/bin/python gm_server.py            (broker on this computer)
       .venv/bin/python gm_server.py otherhost
Then open http://localhost:8080 (or http://<this-computer>.local:8080 from a
phone or tablet on the same network).
"""

import json
import mimetypes
import os
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

import paho.mqtt.client as mqtt

HERE = Path(__file__).resolve().parent
STATIC = HERE / "static"  # sounds, images etc. for the page, served at /static/...
PORT = int(os.environ.get("GM_PORT", 8080))
MQTT_PORT = int(os.environ.get("MQTT_PORT", 1883))
ALLOWED_COMMANDS = {"reset", "status", "solve", "unsolve"}


class Snapshot:
    """Latest picture of the room, shared between MQTT and the web requests."""

    def __init__(self):
        self.cond = threading.Condition()
        self.version = 0
        self.data = {"broker": False, "hub": "unknown", "state": None}

    def update(self, **changes):
        with self.cond:
            self.data.update(changes)
            self.version += 1
            self.cond.notify_all()

    def wait_for_change(self, seen_version, timeout):
        with self.cond:
            self.cond.wait_for(lambda: self.version != seen_version, timeout=timeout)
            return self.version, json.dumps(self.data)


snapshot = Snapshot()
mqtt_client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="escape-gm-page")


def on_connect(client, userdata, flags, reason_code, properties):
    snapshot.update(broker=True)
    client.subscribe("escape/hub/status")
    client.subscribe("escape/hub/state")


def on_disconnect(client, userdata, flags, reason_code, properties):
    snapshot.update(broker=False)


def on_message(client, userdata, msg):
    payload = msg.payload.decode(errors="replace")
    if msg.topic == "escape/hub/status":
        snapshot.update(hub=payload)
    elif msg.topic == "escape/hub/state":
        try:
            snapshot.update(state=json.loads(payload))
        except ValueError:
            pass


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path in ("/", "/index.html"):
            body = (HERE / "gm.html").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/events":
            self.stream_events()
        elif self.path.startswith("/static/"):
            self.send_static()
        else:
            self.send_error(404)

    def send_static(self):
        name = unquote(urlsplit(self.path).path).removeprefix("/static/")
        try:
            path = (STATIC / name).resolve()
            # Never serve anything outside the static folder (e.g. /static/../hub.py).
            if not path.is_relative_to(STATIC) or not path.is_file():
                raise FileNotFoundError
            body = path.read_bytes()
        except (OSError, ValueError):
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", mimetypes.guess_type(path.name)[0] or "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    def stream_events(self):
        """Server-Sent Events: push the snapshot to the page whenever it changes."""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        seen = -1
        try:
            while True:
                version, data = snapshot.wait_for_change(seen, timeout=15)
                if version != seen:
                    seen = version
                    self.wfile.write(f"data: {data}\n\n".encode())
                else:
                    self.wfile.write(b": keepalive\n\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass  # page closed

    def do_POST(self):
        if self.path != "/cmd":
            self.send_error(404)
            return
        length = int(self.headers.get("Content-Length", 0))
        cmd = self.rfile.read(length).decode(errors="replace").strip()
        if cmd.split(" ")[0] not in ALLOWED_COMMANDS:
            self.send_error(400, "Unknown command")
            return
        mqtt_client.publish("escape/hub/cmd", cmd)
        self.send_response(204)
        self.end_headers()

    def log_message(self, fmt, *args):
        pass  # keep the terminal quiet


def main():
    host = sys.argv[1] if len(sys.argv) > 1 else "localhost"
    mqtt_client.on_connect = on_connect
    mqtt_client.on_disconnect = on_disconnect
    mqtt_client.on_message = on_message
    mqtt_client.connect_async(host, MQTT_PORT)
    mqtt_client.loop_start()  # runs MQTT in the background, reconnecting as needed

    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    server.daemon_threads = True
    name = socket.gethostname()
    if not name.endswith(".local"):
        name += ".local"
    print(f"Game-master page: http://localhost:{PORT}")
    print(f"  from a phone or tablet on this network: http://{name}:{PORT}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Game-master page stopped.")


if __name__ == "__main__":
    main()
