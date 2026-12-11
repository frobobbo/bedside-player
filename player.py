import argparse
import hashlib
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
DOWNLOAD_COUNT = 3
BUTTON_DEBOUNCE_SECONDS = 0.02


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


def cached_episode(cache, root, episode):
    digest = hashlib.sha256(os.fsencode(root / episode)).hexdigest()
    return cache / f"{digest}{episode.suffix.lower()}"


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
        app_dir = Path(__file__).resolve().parent
        self.version = (app_dir / "VERSION").read_text(encoding="utf-8").strip()
        self.update_checkout = app_dir / "checkout"
        self.update_status = ipc.with_name("bedside-player-update.status")
        self.update_check_status = state.path.with_name("update-check.status")
        self.mpv_config = state.path.parent / "mpv"
        self.root = Path(config["media_root"])
        self.local_playback = config.get("local_playback", True)
        self.episode_cache = state.path.parent / "episodes"
        self.next_cached_episode = None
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
        self.network_buffer_seconds = config.get("network_buffer_seconds", 15)
        self.debug_logging = config.get("debug_logging", False)
        self.connection_led = None
        self.next_led_check = 0
        self.bluetooth_lock = threading.Lock()
        self.devices = {}

    @property
    def active(self):
        return self.pending or self.process is not None

    def playback_setting(self, key, default):
        return self.state.snapshot().get(key, self.config.get(key, default))

    def cached_rotation(self):
        return json.loads((self.episode_cache / "rotation.json").read_text(encoding="utf-8"))

    def cache_ready(self, selection):
        try:
            manifest = self.cached_rotation()
            if (manifest["root"] != str(self.root)
                    or set(manifest["folders"]) != set(selection["folders"])):
                return False
            rotation = manifest["episodes"]
            cursor = selection.get("episode")
            if cursor in rotation:
                rotation = rotation[rotation.index(cursor):]
            elif cursor and cursor != manifest["saved_episode"]:
                return False
            needed = min(DOWNLOAD_COUNT, manifest.get("rotation_size", DOWNLOAD_COUNT))
            return 0 < needed <= len(rotation) and all(
                cached_episode(self.episode_cache, self.root, Path(episode)).is_file()
                for episode in rotation[:needed]
            )
        except (OSError, ValueError, KeyError, TypeError):
            return False

    def queue_startup_download(self):
        if not self.local_playback or not self.config.get("download_on_startup", True):
            return
        selection = self.state.snapshot()
        if not selection.get("folders") or self.cache_ready(selection):
            return
        try:
            subprocess.run(["systemctl", "--user", "start", "--no-block",
                            "bedside-player-cache.service"], check=True, timeout=3)
        except (OSError, subprocess.SubprocessError):
            logging.exception("Could not queue the startup episode download")

    def update_check(self):
        try:
            status = json.loads(self.update_check_status.read_text(encoding="utf-8"))
            if isinstance(status, dict) and isinstance(status.get("message"), str):
                return status.get("available") is True, status["message"]
        except (OSError, ValueError):
            pass
        return False, "Waiting for a successful update check."

    def mpv_command(self, *command):
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(1)
            client.connect(str(self.ipc))
            client.sendall((json.dumps({"command": command}) + "\n").encode("utf-8"))

    def bluetooth_sink(self, address=None):
        address = address or self.earbuds_mac
        if not address:
            return None
        result = subprocess.run(["pactl", "list", "short", "sinks"], capture_output=True,
                                text=True, timeout=2, check=True)
        device = address.upper().replace(":", "_")
        for line in result.stdout.splitlines():
            fields = line.split()
            if len(fields) > 1 and fields[1].split(".")[1:2] == [device]:
                if fields[1].startswith(("bluez_output.", "bluez_sink.")):
                    return fields[1]
        return None

    def check_playback_sink(self):
        sink = self.bluetooth_sink()
        if self.connection_led is not None:
            self.connection_led.value = bool(sink)
        return sink

    def refresh_idle_led(self, now):
        if self.connection_led is None or self.pending or now < self.next_led_check:
            return
        self.next_led_check = now + 2
        address = self.state.snapshot().get("earbuds_mac") or self.config.get("earbuds_mac")
        try:
            ready = bool(address and self.bluetooth_sink(address))
        except (OSError, subprocess.SubprocessError):
            ready = False
        self.connection_led.value = ready

    def stop(self, message="Stopped"):
        if self.active:
            logging.debug("Stopping playback: %s", message)
        self.pending = False
        self.deadline = None
        process, self.process = self.process, None
        if process and process.poll() is None:
            try:
                self.mpv_command("quit-watch-later")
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
            self.status = "Select at least one folder on the Shows tab."
            return
        self.status = "Reading show folders…"
        cursor = selected.get("episode")
        if self.local_playback:
            try:
                manifest = self.cached_rotation()
            except (FileNotFoundError, ValueError):
                self.status = "No local episodes yet. Wait for the scheduled download."
                return
            if (manifest["root"] != str(self.root)
                    or set(manifest["folders"]) != set(selected["folders"])):
                self.status = "Show selection changed. Wait for the next local download."
                return
            self.rotation = [Path(episode) for episode in manifest["episodes"]]
            self.next_cached_episode = manifest["next_episode"]
            if cursor and Path(cursor) not in self.rotation and cursor != manifest["saved_episode"]:
                self.status = "The saved episode is not downloaded yet. Wait for the next download."
                return
        else:
            self.rotation = episodes(self.root, selected["folders"])
        if not self.rotation:
            self.status = "No playable episodes found in the selected folders."
            return
        self.index = next((index for index, path in enumerate(self.rotation)
                           if str(path) == cursor), 0)
        self.pending = True
        self.connect_until = time.monotonic() + 25
        self.next_check = 0
        self.status = "Waiting for earbuds…"

    def play_episode(self):
        episode = self.rotation[self.index]
        source = self.root / episode
        playback_file = source
        if self.local_playback:
            playback_file = cached_episode(self.episode_cache, self.root, episode)
            if not playback_file.is_file():
                self.stop("Episode is not downloaded yet. Wait for the next download.")
                return
            self.migrate_bookmark(source, playback_file)
        self.mpv_config.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.state.save(episode=str(episode))
        self.ipc.unlink(missing_ok=True)
        command = [
            "mpv", f"--config-dir={self.mpv_config}", "--no-video", "--ytdl=no",
            "--audio-display=no", "--ao=pulse", f"--audio-device=pulse/{self.sink}",
            f"--input-ipc-server={self.ipc}", "--save-position-on-quit",
            f"--watch-later-directory={self.mpv_config / 'watch_later'}",
            "--watch-later-options=start",
            "--resume-playback-check-mtime=yes",
            f"--volume={self.playback_setting('volume', 35)}",
        ]
        if not self.local_playback and self.network_buffer_seconds:
            command.extend([
                "--cache=yes", f"--cache-secs={self.network_buffer_seconds}",
                "--demuxer-max-bytes=24MiB", "--demuxer-max-back-bytes=4MiB",
                "--cache-pause=yes", "--cache-pause-initial=yes",
                f"--cache-pause-wait={min(2, self.network_buffer_seconds)}",
            ])
        else:
            command.append("--cache=no")
        if self.debug_logging:
            command.extend(["--terminal=yes", "--input-terminal=no", "--quiet", "--msg-level=all=v"])
        else:
            command.append("--no-terminal")
        logging.debug("Starting %s on %s", playback_file, self.sink)
        self.process = subprocess.Popen([*command, "--", str(playback_file)],
                                        stdin=subprocess.DEVNULL)
        self.status = f"Playing · {episode}"

    def migrate_bookmark(self, source, playback_file):
        # mpv keys watch-later files by the MD5 of the input path.
        bookmarks = self.mpv_config / "watch_later"
        old_key = hashlib.md5(os.fsencode(source), usedforsecurity=False).hexdigest()
        new_key = hashlib.md5(os.fsencode(playback_file), usedforsecurity=False).hexdigest()
        for old, new in ((old_key.upper(), new_key.upper()), (old_key, new_key)):
            previous, current = bookmarks / old, bookmarks / new
            if previous.is_file() and not current.exists():
                previous.replace(current)
                return

    def tick(self):
        now = time.monotonic()
        if self.pending and now >= self.next_check:
            self.sink = self.check_playback_sink()
            if self.sink:
                self.pending = False
                minutes = self.playback_setting("sleep_minutes", 45)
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
            self.refresh_idle_led(now)
            return
        if self.deadline is not None and now >= self.deadline:
            self.stop("Stopped · sleep timer")
            return
        if now >= self.next_check:
            self.next_check = now + 1
            if self.check_playback_sink() != self.sink:
                self.stop("Stopped · earbuds disconnected")
                return
        code = self.process.poll()
        if code == 0:
            if self.local_playback and self.index == len(self.rotation) - 1:
                self.state.save(episode=self.next_cached_episode)
                self.stop("Local episodes finished. The next download will continue the rotation.")
                return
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
                elif event == "settings" and self.process is not None:
                    try:
                        self.mpv_command("set_property", "volume", self.playback_setting("volume", 35))
                    except OSError:
                        logging.warning("Could not apply volume to the current episode", exc_info=True)
                self.tick()
            except (OSError, subprocess.SubprocessError) as error:
                logging.exception("Playback operation failed")
                if self.connection_led is not None:
                    self.connection_led.off()
                self.stop(f"Playback unavailable · {error}")


PAGE = """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Bedside Player</title>
<style>
body{background:#171824;color:#f4f0ff;font:16px system-ui;margin:0}
main{max-width:36rem;margin:4rem auto;padding:0 1.25rem}
h1{font-size:2.3rem;letter-spacing:-.04em;margin-bottom:.5rem}
.version{color:#c4bacf;font-size:.875rem;margin:.35rem 0}
.status{color:#d9c9fb;overflow-wrap:anywhere}
fieldset{border:1px solid #484357;border-radius:12px;padding:1rem;margin:1.5rem 0}
label{display:flex;align-items:center;gap:.75rem;padding:.65rem 0;cursor:pointer}
input[type=checkbox]{width:1.2rem;height:1.2rem;accent-color:#c6a8ff}
input[type=number]{font:inherit;width:6rem;padding:.35rem;border:1px solid #696177;
border-radius:6px;background:#222333;color:inherit}
nav{display:flex;gap:.5rem;margin:1.25rem 0;border-bottom:1px solid #484357}
nav a{margin:0;padding:.65rem 1rem;border-radius:8px 8px 0 0;text-decoration:none}
nav a[aria-current=page]{background:#332947;color:#f4f0ff;font-weight:700}
select{display:block;max-width:100%;margin:.75rem 0;padding:.4rem;font:inherit}
button{background:#c6a8ff;color:#221737;border:0;border-radius:8px;font:inherit;
font-weight:700;padding:.75rem 1.1rem;cursor:pointer}
button:disabled{background:#423b50;color:#c4bacf;cursor:default}
a{color:#d9c9fb;margin-left:1rem}
</style>
<main><h1>Bedside Player</h1><p class="version">Version {version}</p>{navigation}{notice}{content}</main>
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
if (playback) refreshPlayback();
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
            if path not in {"/", "/shows"}:
                self.send_error(404)
                return
            messages = {
                "/shows?saved=1": "Rotation saved. Changes apply the next time you start playback.",
                "/?settings=saved": "Playback settings saved.",
                "/?update=started": "Update started. Refresh Settings after the player restarts.",
                "/?bluetooth=scanned": "Scan finished. Select your earbuds below.",
                "/?bluetooth=paired": "Earbuds paired. The next playback start will use them.",
            }
            self.render(messages.get(self.path, ""), tab=path)

        def render(self, message="", status=200, tab="/"):
            notice = f'<p role="status">{escape(message)}</p>' if message else ""
            current_page = ' aria-current="page"'
            navigation = '<nav aria-label="Bedside Player sections">' + "".join(
                f'<a href="{path}"{current_page if path == tab else ""}>{label}</a>'
                for path, label in (("/", "Settings"), ("/shows", "Shows"))
            ) + '</nav>'
            if tab == "/shows":
                content, status = self.shows_page(status)
            else:
                content = self.settings_page()
            parts = {"version": escape(player.version), "navigation": navigation,
                     "notice": notice, "content": content}
            self.reply(status, re.sub(r"\{(version|navigation|notice|content)\}",
                                      lambda match: parts[match[1]], PAGE))

        def settings_page(self):
            action = "stop" if player.active else "play"
            playback = (
                f'<p class="status" id="playback-status" role="status">{escape(player.status)}</p>'
                f'<form method="post" action="/playback">{token_input}'
                f'<button id="playback-button" name="action" value="{action}">{action.capitalize()}</button>'
                '</form>'
            )
            volume = escape(str(player.playback_setting("volume", 35)))
            sleep_minutes = escape(str(player.playback_setting("sleep_minutes", 45)))
            settings = (
                f'<form method="post" action="/settings">{token_input}'
                '<fieldset><legend>Playback settings</legend>'
                '<label>Volume (%)'
                f'<input type="number" name="volume" min="0" max="100" value="{volume}" required></label>'
                '<label>Sleep timer (minutes)'
                f'<input type="number" name="sleep_minutes" min="0" max="1440" value="{sleep_minutes}" required></label>'
                '<p>Volume changes apply during playback. Timer changes apply the next time you press Play. '
                'Set the timer to 0 for continuous playback.</p>'
                '<button>Save settings</button></fieldset></form>'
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
            update = ""
            if player.update_checkout.is_file():
                update_messages = []
                try:
                    update_messages.append(player.update_status.read_text(encoding="utf-8").strip())
                except OSError:
                    pass
                available, check_message = player.update_check()
                update_messages.append(check_message)
                disabled = "" if available else " disabled"
                update = (
                    f'<form method="post" action="/update">{token_input}'
                    '<fieldset><legend>Software update</legend>'
                    '<p>Install the latest app code from Git. The player will restart.</p>'
                    + "".join(f'<p role="status">{escape(message)}</p>' for message in update_messages if message)
                    + f'<button{disabled}>Update Bedside Player</button></fieldset></form>'
                )
            return playback + settings + bluetooth + "</fieldset>" + update

        def shows_page(self, status):
            try:
                selected = set(player.state.snapshot().get("folders", []))
                options = []
                for name in folders(player.root):
                    checked = " checked" if name in selected else ""
                    safe = escape(name)
                    options.append(f'<label><input type="checkbox" name="show" value="{safe}"{checked}>{safe}</label>')
                form = (f'<form method="post" action="/shows">{token_input}'
                        '<fieldset><legend>Shows in rotation</legend>'
                        + ("".join(options) or "<p>No show folders found.</p>")
                        + '</fieldset><button>Save rotation</button><a href="/shows">Refresh</a></form>')
            except OSError:
                return '<p>The media share is unavailable.</p><a href="/shows">Retry</a>', 503
            return form, status

        def do_POST(self):
            path = self.path.split("?")[0]
            if path not in {"/", "/shows", "/settings", "/playback", "/update", "/bluetooth/scan", "/bluetooth/pair"}:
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
            if path == "/settings":
                self.save_settings(fields)
                return
            if path == "/update":
                self.start_update()
                return
            if path.startswith("/bluetooth/"):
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
            self.redirect("/shows?saved=1")

        def save_settings(self, fields):
            try:
                volume = int(fields.get("volume", [""])[0])
                sleep_minutes = int(fields.get("sleep_minutes", [""])[0])
                if not 0 <= volume <= 100 or not 0 <= sleep_minutes <= 1440:
                    raise ValueError
            except ValueError:
                self.render("Enter a volume from 0 to 100 and a timer from 0 to 1440 minutes.", 400)
                return
            try:
                player.state.save(volume=volume, sleep_minutes=sleep_minutes)
            except OSError:
                self.render("Unable to save playback settings.", 503)
                return
            player.events.put("settings")
            self.redirect("/?settings=saved")

        def start_update(self):
            available, _ = player.update_check()
            if not available:
                self.render("No update is currently available to install.", 409)
                return
            try:
                checkout = Path(player.update_checkout.read_text(encoding="utf-8").strip())
                script = checkout / "update.sh"
                if not checkout.is_absolute() or not script.is_file():
                    raise FileNotFoundError(script)
                subprocess.run([
                    "systemd-run", "--user", "--collect", "--unit=bedside-player-update",
                    "/bin/bash", str(script), "--app-only",
                ], stdin=subprocess.DEVNULL, capture_output=True, timeout=5, check=True)
            except (OSError, subprocess.SubprocessError):
                logging.exception("Could not start the Bedside Player updater")
                self.render("Could not start the updater. An update may already be running.", 503)
                return
            self.redirect("/?update=started")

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
    if type(config.get("local_playback", True)) is not bool:
        parser.error("local_playback must be true or false")
    if type(config.get("download_on_startup", True)) is not bool:
        parser.error("download_on_startup must be true or false")
    buffer_seconds = config.get("network_buffer_seconds", 15)
    if type(buffer_seconds) is not int or not 0 <= buffer_seconds <= 120:
        parser.error("network_buffer_seconds must be an integer from 0 to 120")
    if type(config.get("debug_logging", False)) is not bool:
        parser.error("debug_logging must be true or false")
    logging.basicConfig(level=logging.DEBUG if config.get("debug_logging", False) else logging.WARNING)
    button_pin = config.get("gpio", 22)
    led_pin = config.get("connection_led_gpio")
    if not args.no_gpio and led_pin is not None:
        if type(led_pin) is not int or not 2 <= led_pin <= 27 or led_pin == button_pin:
            parser.error("connection_led_gpio must be a free BCM GPIO from 2 to 27, or null")
    state_dir = Path.home() / ".local/state/bedside-player"
    state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    run_dir = Path(os.environ.get("XDG_RUNTIME_DIR", state_dir))
    player = Player(config, State(state_dir / "state.json"), run_dir / "bedside-mpv.sock")
    with ThreadingHTTPServer((config.get("bind", "0.0.0.0"), config.get("port", 8080)),
                             handler_for(player, os.urandom(24).hex())) as server:
        button = None
        if not args.no_gpio:
            from gpiozero import Button, LED
            button = Button(button_pin, pull_up=True, bounce_time=BUTTON_DEBOUNCE_SECONDS)
            button.when_pressed = lambda: player.events.put("toggle")
            if led_pin is not None:
                player.connection_led = LED(led_pin, initial_value=False)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        signal.signal(signal.SIGTERM, lambda *_: player.events.put("shutdown"))
        signal.signal(signal.SIGINT, lambda *_: player.events.put("shutdown"))
        try:
            if not args.no_gpio:
                player.queue_startup_download()
            player.run()
        finally:
            if player.connection_led is not None:
                player.connection_led.off()
                player.connection_led.close()
            if button is not None:
                button.close()
            server.shutdown()


if __name__ == "__main__":
    main()
