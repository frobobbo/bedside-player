import json
import os
import subprocess
from datetime import datetime
from pathlib import Path


def check_update(app_dir):
    checkout = Path((app_dir / "checkout").read_text(encoding="utf-8").strip())
    installed = (app_dir / "REVISION").read_text(encoding="utf-8").strip()

    def git(*args, check=True):
        return subprocess.run(
            ["git", "-C", str(checkout), *args], check=check,
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=45,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        )

    branch = git("symbolic-ref", "--short", "HEAD").stdout.strip()
    remote = git("config", "--get", f"branch.{branch}.remote").stdout.strip()
    git("fetch", "--no-tags", "--", remote)
    upstream = git("rev-parse", "@{upstream}").stdout.strip()
    if upstream == installed:
        return False, "You’re up to date."
    ancestry = git("merge-base", "--is-ancestor", installed, upstream, check=False)
    if ancestry.returncode == 1:
        return False, "The installed revision differs from the upstream history. Check the Git checkout."
    ancestry.check_returncode()
    version = git("show", f"{upstream}:VERSION", check=False).stdout.strip()
    current = (app_dir / "VERSION").read_text(encoding="utf-8").strip()
    if version and version != current:
        return True, f"Version {version} is available."
    return True, f"A newer Git revision is available ({upstream[:8]})."


def main():
    import fcntl

    app_dir = Path(__file__).resolve().parent
    state_dir = Path.home() / ".local/state/bedside-player"
    state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    status = state_dir / "update-check.status"
    lock = Path(os.environ["XDG_RUNTIME_DIR"]) / "bedside-player-update.lock"
    with lock.open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Update check skipped because an update is already running.")
            return
        try:
            available, message = check_update(app_dir)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            detail = getattr(error, "stderr", "") or str(error)
            print(detail.strip(), flush=True)
            available = False
            message = "Could not check for updates. See the update-check service log."
        checked = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M %Z")
        temporary = status.with_suffix(".tmp")
        temporary.write_text(json.dumps({
            "available": available,
            "message": f"{message} Last checked {checked}.",
        }), encoding="utf-8")
        temporary.replace(status)


if __name__ == "__main__":
    main()
