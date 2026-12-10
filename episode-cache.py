import argparse
import fcntl
import json
import re
import shutil
import tempfile
from pathlib import Path

from player import DOWNLOAD_COUNT, MEDIA, State, cached_episode, episodes


FREE_SPACE_RESERVE = 512 * 1024 * 1024
CLEANUP_THRESHOLD = 80
CACHE_DIGEST = re.compile(r"[0-9a-f]{64}")


def drive_usage_percent(cache):
    usage = shutil.disk_usage(cache)
    return 100 * usage.used / (usage.used + usage.free)


def cleanup(cache):
    if not cache.is_dir() or drive_usage_percent(cache) < CLEANUP_THRESHOLD:
        return

    try:
        manifest = json.loads((cache / "rotation.json").read_text(encoding="utf-8"))
        root = Path(manifest["root"])
        protected = {cached_episode(cache, root, Path(episode)).name
                     for episode in manifest["episodes"]}
    except FileNotFoundError:
        protected = set()
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"Skipping episode cleanup because the current rotation cannot be read: {error}")
        return

    candidates = sorted(
        (item for item in cache.iterdir()
         if CACHE_DIGEST.fullmatch(item.stem) and item.suffix in MEDIA and item.name not in protected
         and not item.is_symlink() and item.is_file()),
        key=lambda item: item.stat().st_mtime_ns,
    )
    for item in candidates:
        if drive_usage_percent(cache) < CLEANUP_THRESHOLD:
            return
        item.unlink()
        print(f"Removed old cached episode {item.name}", flush=True)
    if drive_usage_percent(cache) >= CLEANUP_THRESHOLD:
        print("Drive is still at least 80% full after removing eligible cached episodes.")


def refresh(config, state):
    if not config.get("local_playback", True):
        print("Local playback is disabled.")
        return
    root = Path(config["media_root"])
    cache = state.path.parent / "episodes"
    selection = state.snapshot()
    folders = selection.get("folders", [])
    rotation = episodes(root, folders) if folders else []
    if not rotation:
        print("No playable episodes in the selected folders. Kept the previous download.")
        return

    start = next((i for i, episode in enumerate(rotation)
                  if str(episode) == selection.get("episode")), 0)
    window = [rotation[(start + offset) % len(rotation)]
              for offset in range(min(DOWNLOAD_COUNT, len(rotation)))]
    cache.mkdir(mode=0o700, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="download-", dir=cache) as staging:
        copies = []
        for episode in window:
            source = root / episode
            destination = cached_episode(cache, root, episode)
            expected = source.stat()
            if destination.is_file():
                current = destination.stat()
                if (current.st_size, current.st_mtime_ns) == (expected.st_size, expected.st_mtime_ns):
                    continue
            copies.append((source, destination, expected))

        needed = sum(expected.st_size for _, _, expected in copies)
        if needed and shutil.disk_usage(cache).free < needed + FREE_SPACE_RESERVE:
            raise OSError("Not enough local space to download episodes and keep 512 MiB free.")
        stage = Path(staging)
        for source, destination, expected in copies:
            print(f"Copying {source}", flush=True)
            copied = stage / destination.name
            shutil.copy2(source, copied)
            actual = copied.stat()
            if (actual.st_size, actual.st_mtime_ns) != (expected.st_size, expected.st_mtime_ns):
                raise OSError(f"Episode changed during download: {source}")

        for _, destination, _ in copies:
            (stage / destination.name).replace(destination)
        manifest = stage / "rotation.json"
        manifest.write_text(json.dumps({
            "root": str(root),
            "folders": folders,
            "saved_episode": selection.get("episode"),
            "rotation_size": len(rotation),
            "episodes": [str(episode) for episode in window],
            "next_episode": str(rotation[(start + len(window)) % len(rotation)]),
        }), encoding="utf-8")
        manifest.replace(cache / "rotation.json")

    print(f"{len(window)} episodes ready for local playback.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--cleanup-only", action="store_true",
                        help="Remove old cached episodes if the drive is at least 80%% full")
    parser.add_argument("config", type=Path)
    args = parser.parse_args()
    config = json.loads(args.config.read_text(encoding="utf-8"))
    state_dir = Path.home() / ".local/state/bedside-player"
    state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    cache = state_dir / "episodes"
    with (state_dir / "episode-cache.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        cleanup(cache)
        if not args.cleanup_only:
            refresh(config, State(state_dir / "state.json"))
            cleanup(cache)


if __name__ == "__main__":
    main()
