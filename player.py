import argparse
import hmac
import json
import logging
import os
import queue
import re
import signal
import socket
import subprocess
import threading
import time
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

from bluetooth import pair_device, scan_devices


MEDIA = {".mkv", ".mp4", ".m4v", ".avi", ".webm", ".mov", ".mp3", ".m4a", ".flac", ".ogg", ".opus", ".wav"}


def natural_key(value):
    return [int(part) if part.isdecimal() else part.casefold()
            for part in re.split(r"([0-9]+)", str(value))]


def folders(root):
    return sorted((entry.name for entry in root.iterdir()
                   if not entry.is_symlink() and entry.is_dir()), key=natural_key)


def episodes(root, selected):
    available = set(folders(root))
    result = []
    for name in sorted(available.intersection(selected), key=natural_key):
        for directory, _, files in os.walk(root / name, onerror=raise_walk_error):
            for filename in files:
                path = Path(directory) / filename
                if path.suffix.lower() in MEDIA and not path.is_symlink() and path.is_file():
                    result.append(path.relative_to(root))
    return sorted(result, key=lambda path: [natural_key(part) for part in path.parts])


def raise_walk_error(error):
    raise error


class State:
    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self.data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}

    def snapshot(self):
        with self.lock:
            return self.data.copy()

    def save(self, **changes):
        with self.lock:
            updated = self.data | changes
            temp = self.path.with_suffix(".tmp")
            temp.write_text(json.dumps(updated, ensure_ascii=False), encoding="utf-8")
            temp.replace(self.path)
            self.data = updated


class Player:
    def __init__(self, config, state, ipc):
        self.config = config
        self.state = state
        self.ipc = ipc
        self.mpv_config = state.path.parent / "mpv"
        self.root = Path(config["media_root"])
        self.events = queue.Queue()
        self.status = "Stopped"
        self.process = None
        self.pending = False
        self.deadline = None
        self.connect_until = 0
        self.next_check = 0
        self.rotation = []
        self.index = 0
        self.sink = None
        self.earbuds_mac = None
        self.bluetooth_lock = threading.Lock()
        self.devices = {}

    @property
    def active(self):
        return self.pending or self.process is not None

    def bluetooth_sink(self):
        result = subprocess.run(["pactl", "list", "short", "sinks"], capture_output=True,
                                text=True, timeout=2, check=True)
        device = self.earbuds_mac.upper().replace(":", "_")
        for line in result.stdout.splitlines():
            fields = line.split()
            if len(fields) > 1 and fields[1].split(".")[1:2] == [device]:
                if fields[1].startswith(("bluez_output.", "bluez_sink.")):
                    return fields[1]
        return None

    def stop(self, message="Stopped"):
        self.pending = False
        self.deadline = None
        process, self.process = self.process, None
        if process and process.poll() is None:
            try:
                with socket.socket(socket.AF_UNIX) as client:
                    client.settimeout(1)
                    client.connect(str(self.ipc))
                    client.sendall(b'{"command":["quit-watch-later"]}\n')
                process.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                process.kill()
                process.wait()
        self.status = message

    def start(self):
        selected = self.state.snapshot()
        self.earbuds_mac = selected.get("earbuds_mac") or self.config.get("earbuds_mac")
        if not self.earbuds_mac:
            self.status = "Pair earbuds on this page before starting playback."
            return
        if not selected.get("folders"):
            self.status = "Select at least one show folder on this page."
            return
        self.status = "Reading show folders…"
        self.rotation = episodes(self.root, selected["folders"])
        if not self.rotation:
            self.status = "No playable episodes found in the selected folders."
            return
        cursor = selected.get("episode")
        self.index = next((index for index, path in enumerate(self.rotation)
                           if str(path) == cursor), 0)
        self.pending = True
        self.connect_until = time.monotonic() + 25
        self.next_check = 0
        self.status = "Waiting for earbuds…"

    def play_episode(self):
        episode = self.rotation[self.index]
        self.mpv_config.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.state.save(episode=str(episode))
        self.ipc.unlink(missing_ok=True)
        self.process = subprocess.Popen([
            "mpv", f"--config-dir={self.mpv_config}", "--no-video", "--no-terminal", "--ytdl=no",
            "--audio-display=no", "--ao=pulse", f"--audio-device=pulse/{self.sink}",
            f"--input-ipc-server={self.ipc}", "--save-position-on-quit",
            f"--watch-later-directory={self.mpv_config / 'watch_later'}",
            "--watch-later-options=start",
            "--resume-playback-check-mtime=yes",
            f"--volume={self.config.get('volume', 35)}", "--", str(self.root / episode),
        ], stdin=subprocess.DEVNULL)
        self.status = f"Playing · {episode}"

    def tick(self):
        now = time.monotonic()
        if self.pending and now >= self.next_check:
            self.sink = self.bluetooth_sink()
            if self.sink:
                self.pending = False
                minutes = self.config.get("sleep_minutes", 45)
                self.deadline = now + minutes * 60 if minutes else None
                self.play_episode()
            elif now >= self.connect_until:
                self.stop("Earbuds did not connect. Take them out of the case and press again.")
            else:
                subprocess.run(["bluetoothctl", "--timeout", "3", "connect",
                                self.earbuds_mac], stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=5, check=False)
            self.next_check = time.monotonic() + 1
        if self.process is None:
            return
        if self.deadline is not None and now >= self.deadline:
            self.stop("Stopped · sleep timer")
            return
        if now >= self.next_check:
            self.next_check = now + 1
            if self.bluetooth_sink() != self.sink:
                self.stop("Stopped · earbuds disconnected")
                return
        code = self.process.poll()
        if code == 0:
            self.index = (self.index + 1) % len(self.rotation)
            self.play_episode()
        elif code is not None:
            self.stop(f"Playback failed (mpv exit {code}). Press the button to retry.")

    def run(self):
        while True:
            try:
                event = self.events.get(timeout=0.25)
            except queue.Empty:
                event = None
            if event == "shutdown":
                self.stop()
                return
            try:
                if event == "stop" or (event == "toggle" and self.active):
                    self.stop()
                elif event in {"play", "toggle"} and not self.active:
                    self.start()
                self.tick()
            except (OSError, subprocess.SubprocessError) as error:
                logging.exception("Playback operation failed")
                self.stop(f"Playback unavailable · {error}")


PAGE = """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Bedside Player</title>
<style>
body{background:#171824;color:#f4f0ff;font:16px system-ui;margin:0}
main{max-width:36rem;margin:4rem auto;padding:0 1.25rem}
h1{font-size:2.3rem;letter-spacing:-.04em;margin-bottom:.5rem}
.status{color:#d9c9fb;overflow-wrap:anywhere}
fieldset{border:1px solid #484357;border-radius:12px;padding:1rem;margin:1.5rem 0}
label{display:flex;align-items:center;gap:.75rem;padding:.65rem 0;cursor:pointer}
input{width:1.2rem;height:1.2rem;accent-color:#c6a8ff}
select{display:block;max-width:100%;margin:.75rem 0;padding:.4rem;font:inherit}
button{background:#c6a8ff;color:#221737;border:0;border-radius:8px;font:inherit;
font-weight:700;padding:.75rem 1.1rem;cursor:pointer}
a{color:#d9c9fb;margin-left:1rem}
</style>
<main><h1>Bedside Player</h1><p class="status" id="playback-status" role="status">{status}</p>
{playback}{notice}{bluetooth}{form}</main>
<script>
const statusLine = document.getElementById("playback-status");
const playback = document.getElementById("playback-button");
async function refreshPlayback() {
    try {
        const response = await fetch("/playback", {cache: "no-store"});
        if (response.ok) {
            const state = await response.json();
            if (statusLine.textContent !== state.status) statusLine.textContent = state.status;
            playback.value = state.active ? "stop" : "play";
            playback.textContent = state.active ? "Stop" : "Play";
        }
    } catch {
        // Keep the form usable if the Pi is briefly unreachable.
    } finally {
        setTimeout(refreshPlayback, 1500);
    }
}
refreshPlayback();
</script></html>"""


def handler_for(player, token):
    token_input = f'<input type="hidden" name="token" value="{token}">'

    class Handler(BaseHTTPRequestHandler):
        def reply(self, status, page, content_type="text/html; charset=utf-8"):
            body = page.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = self.path.split("?")[0]
            if path == "/playback":
                self.reply(200, json.dumps({"active": player.active, "status": player.status}),
                           "application/json")
                return
            if path != "/":
                self.send_error(404)
                return
            messages = {
                "/?saved=1": "Selection saved.",
                "/?bluetooth=scanned": "Scan finished. Select your earbuds below.",
                "/?bluetooth=paired": "Earbuds paired. The next playback start will use them.",
            }
            self.render(messages.get(self.path, ""))

        def render(self, message="", status=200):
            notice = f'<p role="status">{escape(message)}</p>' if message else ""
            action = "stop" if player.active else "play"
            playback = (
                f'<form method="post" action="/playback">{token_input}'
                f'<button id="playback-button" name="action" value="{action}">{action.capitalize()}</button>'
                '</form>'
            )
            selection = player.state.snapshot()
            address = selection.get("earbuds_mac") or player.config.get("earbuds_mac")
            devices = player.devices
            name = devices.get(address) or selection.get("earbuds_name") or address
            current = f"Selected: {name}" if address else "No earbuds selected."
            bluetooth = (
                f'<fieldset><legend>Bluetooth earbuds</legend><p>{escape(current)}</p>'
                '<p>Put the earbuds in pairing mode before scanning.</p>'
                f'<form method="post" action="/bluetooth/scan">{token_input}'
                '<button>Scan for earbuds</button></form>'
            )
            if devices:
                options = "".join(
                    f'<option value="{mac}">{escape(name)} ({mac})</option>'
                    for mac, name in devices.items()
                )
                bluetooth += (
                    f'<form method="post" action="/bluetooth/pair">{token_input}'
                    f'<label for="device">Bluetooth device</label><select id="device" name="device" required>'
                    f'<option value="">Choose your earbuds</option>{options}</select>'
                    '<button>Pair and use earbuds</button></form>'
                )
            bluetooth += "</fieldset>"
            try:
                selected = set(player.state.snapshot().get("folders", []))
                options = []
                for name in folders(player.root):
                    checked = " checked" if name in selected else ""
                    safe = escape(name)
                    options.append(f'<label><input type="checkbox" name="show" value="{safe}"{checked}>{safe}</label>')
                form = (f'<form method="post"><input type="hidden" name="token" value="{token}">'
                        '<fieldset><legend>Shows in rotation</legend>'
                        + ("".join(options) or "<p>No show folders found.</p>")
                        + '</fieldset><button>Save rotation</button><a href="/">Refresh</a></form>')
            except OSError:
                form = '<p>The media share is unavailable.</p><a href="/">Retry</a>'
                status = 503 if status == 200 and not message else status
            self.reply(status, PAGE.replace("{playback}", playback).replace("{bluetooth}", bluetooth)
                       .replace("{status}", escape(player.status))
                       .replace("{notice}", notice).replace("{form}", form))

        def do_POST(self):
            path = self.path.split("?")[0]
            if path not in {"/", "/playback", "/bluetooth/scan", "/bluetooth/pair"}:
                self.send_error(404)
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 131072:
                    raise ValueError
                fields = parse_qs(self.rfile.read(length).decode("utf-8"), max_num_fields=4096)
            except (ValueError, TimeoutError):
                self.send_error(400)
                return
            supplied = fields.get("token", [""])[0]
            if not hmac.compare_digest(supplied.encode(), token.encode()):
                self.send_error(403)
                return
            if path == "/playback":
                action = fields.get("action", [""])[0]
                if action not in {"play", "stop"}:
                    self.send_error(400, "Choose Play or Stop.")
                    return
                player.events.put(action)
                self.redirect("/")
                return
            if path != "/":
                self.change_bluetooth(path, fields)
                return
            try:
                selected = set(fields.get("show", []))
                available = folders(player.root)
                if not selected.issubset(available):
                    self.send_error(400, "Show folders changed. Refresh and retry.")
                    return
                player.state.save(folders=[name for name in available if name in selected])
            except OSError:
                self.send_error(503, "Unable to save the selection.")
                return
            self.redirect("/?saved=1")

        def redirect(self, location):
            self.send_response(303)
            self.send_header("Location", location)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def change_bluetooth(self, path, fields):
            if not player.bluetooth_lock.acquire(blocking=False):
                self.render("A Bluetooth operation is already running. Refresh in a moment.", 409)
                return
            try:
                if path == "/bluetooth/scan":
                    player.devices = scan_devices()
                    if not player.devices:
                        self.render("No devices found. Put the earbuds in pairing mode and scan again.")
                        return
                    self.redirect("/?bluetooth=scanned")
                    return
                address = fields.get("device", [""])[0]
                if address not in player.devices:
                    self.render("Scan and select your earbuds first.", 400)
                    return
                pair_device(address)
                player.state.save(earbuds_mac=address, earbuds_name=player.devices[address])
                self.redirect("/?bluetooth=paired")
            except RuntimeError as error:
                self.render(str(error), 503)
            except (OSError, subprocess.SubprocessError):
                logging.exception("Bluetooth setup failed")
                self.render("The Pi could not complete Bluetooth setup. Try again or check the player log.", 503)
            finally:
                player.bluetooth_lock.release()

        def setup(self):
            self.request.settimeout(15)
            super().setup()

    return Handler


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("config", type=Path)
    parser.add_argument("--no-gpio", action="store_true", help="Start only the web interface for testing")
    args = parser.parse_args()
    config = json.loads(args.config.read_text(encoding="utf-8"))
    state_dir = Path.home() / ".local/state/bedside-player"
    state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    run_dir = Path(os.environ.get("XDG_RUNTIME_DIR", state_dir))
    player = Player(config, State(state_dir / "state.json"), run_dir / "bedside-mpv.sock")
    with ThreadingHTTPServer((config.get("bind", "0.0.0.0"), config.get("port", 8080)),
                             handler_for(player, os.urandom(24).hex())) as server:
        button = None
        if not args.no_gpio:
            from gpiozero import Button
            button = Button(config.get("gpio", 17), pull_up=True, bounce_time=0.12)
            button.when_pressed = lambda: player.events.put("toggle")
        threading.Thread(target=server.serve_forever, daemon=True).start()
        signal.signal(signal.SIGTERM, lambda *_: player.events.put("shutdown"))
        signal.signal(signal.SIGINT, lambda *_: player.events.put("shutdown"))
        try:
            player.run()
        finally:
            if button is not None:
                button.close()
            server.shutdown()


if __name__ == "__main__":
    main()
