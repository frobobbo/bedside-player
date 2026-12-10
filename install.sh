#!/usr/bin/env bash
set -euo pipefail

source_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
app_dir="$HOME/.local/share/bedside-player"
config_dir="$HOME/.config/bedside-player"

install_app() {
    mkdir -p "$app_dir" "$HOME/.config/systemd/user"
    install -m 644 "$source_dir/player.py" "$source_dir/bluetooth.py" \
        "$source_dir/VERSION" "$source_dir/check-update.py" "$source_dir/episode-cache.py" "$app_dir/"
    install -m 644 "$source_dir/bedside-player.service" \
        "$source_dir/bedside-player-update-check.service" "$source_dir/bedside-player-update-check.timer" \
        "$source_dir/bedside-player-cache.service" "$source_dir/bedside-player-cache.timer" \
        "$HOME/.config/systemd/user/"
    if [[ -f "$source_dir/update.sh" && "$(git -C "$source_dir" rev-parse --show-toplevel 2>/dev/null)" == "$source_dir" ]]; then
        git -C "$source_dir" rev-parse HEAD > "$app_dir/REVISION"
        printf '%s\n' "$source_dir" > "$app_dir/checkout"
    else
        rm -f -- "$app_dir/checkout"
    fi
    rm -f -- "$HOME/.local/state/bedside-player/update-check.status"
    systemctl --user daemon-reload
    systemctl --user enable bedside-player-update-check.timer
    systemctl --user restart bedside-player-update-check.timer
    systemctl --user enable bedside-player-cache.timer
    systemctl --user restart bedside-player-cache.timer
}

if [[ ${1:-} == --app-only && $# == 1 ]]; then
    if [[ $EUID == 0 || -z ${XDG_RUNTIME_DIR:-} || ! -f "$config_dir/config.json" ]]; then
        echo "App-only updates require an existing installation and its regular Pi user." >&2
        exit 2
    fi
    install_app
    systemctl --user restart bedside-player.service
    exit
fi

if [[ $# -lt 1 || $# -gt 2 || ! $1 =~ ^[A-Za-z0-9._-]+:/[A-Za-z0-9_./-]*$ ]]; then
    echo "Usage: bash install.sh NAS_HOST:/export/path [AA:BB:CC:DD:EE:FF]" >&2
    exit 2
fi
earbuds_mac="${2:-}"
if [[ -n $earbuds_mac && ! $earbuds_mac =~ ^([[:xdigit:]]{2}:){5}[[:xdigit:]]{2}$ ]]; then
    echo "Invalid Bluetooth address: $earbuds_mac" >&2
    exit 2
fi
if [[ $EUID == 0 || -z ${XDG_RUNTIME_DIR:-} ]]; then
    echo "Run from an SSH or console login as your regular Pi user. The installer uses sudo when needed." >&2
    exit 2
fi

mkdir -p "$app_dir" "$config_dir" "$HOME/.config/systemd/user"
sudo apt-get update
sudo apt-get install -y bluez mpv nfs-common pipewire-audio pulseaudio-utils python3-dbus python3-gpiozero python3-lgpio
sudo systemctl enable --now bluetooth.service
sudo loginctl enable-linger "$(id -un)"
if ! id -nG | tr ' ' '\n' | grep -qx gpio; then
    sudo usermod -aG gpio "$(id -un)"
    echo "GPIO access added. Reboot after installation so the service picks up the new group."
fi

wireplumber_version="$(dpkg-query -W -f='${Version}' wireplumber)"
if dpkg --compare-versions "$wireplumber_version" ge 0.5; then
    mkdir -p "$HOME/.config/wireplumber/wireplumber.conf.d"
    cat > "$HOME/.config/wireplumber/wireplumber.conf.d/90-bedside-bluetooth.conf" <<'EOF'
wireplumber.profiles = {
  main = {
    monitor.bluez.seat-monitoring = disabled
  }
}
wireplumber.settings = {
  linking.allow-moving-streams = false
  linking.follow-default-target = false
}
EOF
else
    mkdir -p "$HOME/.config/wireplumber/bluetooth.lua.d" "$HOME/.config/wireplumber/policy.lua.d"
    cat > "$HOME/.config/wireplumber/bluetooth.lua.d/90-bedside-bluetooth.lua" <<'EOF'
bluez_monitor.properties["with-logind"] = false
EOF
    cat > "$HOME/.config/wireplumber/policy.lua.d/90-bedside-routing.lua" <<'EOF'
default_policy.policy["move"] = false
default_policy.policy["follow"] = false
EOF
fi

sudo mkdir -p /mnt/bedside
sudo tee /etc/systemd/system/mnt-bedside.mount >/dev/null <<EOF
[Unit]
Description=Bedside Player NFS share

[Mount]
What=$1
Where=/mnt/bedside
Type=nfs
Options=ro,nosuid,nodev,noexec,_netdev,soft,timeo=30,retrans=2
TimeoutSec=12
EOF
sudo tee /etc/systemd/system/mnt-bedside.automount >/dev/null <<'EOF'
[Unit]
Description=Mount the Bedside Player share on demand

[Automount]
Where=/mnt/bedside

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable --now mnt-bedside.automount

if [[ ! -e "$config_dir/config.json" ]]; then
    cat > "$config_dir/config.json" <<EOF
{
  "media_root": "/mnt/bedside",
  "earbuds_mac": "${earbuds_mac^^}",
  "gpio": 17,
  "connection_led_gpio": null,
  "bind": "0.0.0.0",
  "port": 8080,
  "sleep_minutes": 45,
  "local_playback": true,
  "download_on_startup": true,
  "network_buffer_seconds": 15,
  "debug_logging": false,
  "volume": 35
}
EOF
else
    echo "Existing config kept at $config_dir/config.json."
fi
install_app
systemctl --user enable --now pipewire.socket pipewire-pulse.socket wireplumber.service
systemctl --user restart wireplumber.service
systemctl --user enable bedside-player.service
if id -nG | tr ' ' '\n' | grep -qx gpio; then
    systemctl --user restart bedside-player.service
fi
echo "Open http://$(hostname):8080 or use the Pi's IP address to pair earbuds and choose shows."
