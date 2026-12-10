import argparse
import json
import shutil
import tempfile
from pathlib import Path

from player import State, cached_episode, episodes


FREE_SPACE_RESERVE = 512 * 1024 * 1024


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
              for offset in range(min(3, len(rotation)))]
    cache.mkdir(mode=0o700, exist_ok=True)
    keep = set()
    with tempfile.TemporaryDirectory(prefix="download-", dir=cache) as staging:
        copies = []
        for episode in window:
            source = root / episode
            destination = cached_episode(cache, root, episode)
            keep.add(destination.name)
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
            "episodes": [str(episode) for episode in window],
            "next_episode": str(rotation[(start + len(window)) % len(rotation)]),
        }), encoding="utf-8")
        manifest.replace(cache / "rotation.json")

    # Only prune files named by the cache's own filename scheme.
    for item in cache.iterdir():
        digest = item.stem
        if (item.name not in keep and len(digest) == 64
                and all(char in "0123456789abcdef" for char in digest)
                and item.is_file()):
            item.unlink()
    print(f"{len(window)} episodes ready for local playback.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("config", type=Path)
    args = parser.parse_args()
    config = json.loads(args.config.read_text(encoding="utf-8"))
    state_dir = Path.home() / ".local/state/bedside-player"
    state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    refresh(config, State(state_dir / "state.json"))


if __name__ == "__main__":
    main()
