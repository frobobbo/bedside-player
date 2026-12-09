#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 0 || $EUID == 0 || -z ${XDG_RUNTIME_DIR:-} ]]; then
    echo "Run bash update.sh on the Pi as the user who installed Bedside Player." >&2
    exit 2
fi

checkout="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd -- "$checkout"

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

nfs_export="$(systemctl show --property=What --value mnt-bedside.mount)"
if [[ ! $nfs_export =~ ^[A-Za-z0-9._-]+:/[A-Za-z0-9_./-]*$ ]]; then
    echo "Could not read the existing NFS export. Run install.sh with the export path first." >&2
    exit 1
fi

git pull --ff-only
if [[ "$(git rev-parse HEAD)" != "$(git rev-parse '@{upstream}')" ]]; then
    echo "The local branch is ahead of its upstream. Use a checkout that matches the upstream branch." >&2
    exit 1
fi

bash "$checkout/install.sh" "$nfs_export"
systemctl --user is-active bedside-player.service
