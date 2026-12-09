#!/usr/bin/env bash
set -euo pipefail

if [[ $# -gt 1 || ( $# -eq 1 && $1 != --app-only ) || $EUID == 0 || -z ${XDG_RUNTIME_DIR:-} ]]; then
    echo "Run bash update.sh on the Pi as the user who installed Bedside Player." >&2
    exit 2
fi
app_only="${1:-}"
if [[ -n $app_only ]]; then
    export GIT_TERMINAL_PROMPT=0
fi

checkout="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd -- "$checkout"
exec 9>"$XDG_RUNTIME_DIR/bedside-player-update.lock"
if ! flock -n 9; then
    echo "A Bedside Player update is already running." >&2
    exit 1
fi
if [[ -n $app_only ]]; then
    update_status="$XDG_RUNTIME_DIR/bedside-player-update.status"
    trap 'result=$?; if (( result == 0 )); then
        printf "%s\n" "Update complete." > "$update_status"
    else
        printf "%s\n" "Update failed. Check the updater log on the Pi." > "$update_status"
    fi' EXIT
    printf '%s\n' "Updating Bedside Player. Refresh this page in a moment." > "$update_status"
fi

if [[ "$(git rev-parse --show-toplevel)" != "$checkout" ]]; then
    echo "Run this script from a Git clone of the Bedside Player repository." >&2
    exit 1
fi
if [[ -n "$(git status --porcelain --untracked-files=no)" ]]; then
    echo "The checkout has local changes. Commit or stash them before updating." >&2
    exit 1
fi
if ! git rev-parse --verify --quiet '@{upstream}' >/dev/null; then
    echo "The current Git branch needs an upstream branch before updating." >&2
    exit 1
fi

if [[ -z $app_only ]]; then
    nfs_export="$(systemctl show --property=What --value mnt-bedside.mount)"
    if [[ ! $nfs_export =~ ^[A-Za-z0-9._-]+:/[A-Za-z0-9_./-]*$ ]]; then
        echo "Could not read the existing NFS export. Run install.sh with the export path first." >&2
        exit 1
    fi
fi

git pull --ff-only
if [[ "$(git rev-parse HEAD)" != "$(git rev-parse '@{upstream}')" ]]; then
    echo "The local branch is ahead of its upstream. Use a checkout that matches the upstream branch." >&2
    exit 1
fi

if [[ -n $app_only ]]; then
    bash "$checkout/install.sh" --app-only
else
    bash "$checkout/install.sh" "$nfs_export"
fi
systemctl --user is-active bedside-player.service
