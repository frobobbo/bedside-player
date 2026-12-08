# Bedside Player

A Raspberry Pi Zero 2 W plays the audio from TV episodes on a read-only NFS
export. The arcade button starts or stops playback. A simple web page lets
you choose which folders are included.

## Recommended OS

Use **Raspberry Pi OS Lite (64-bit), based on Debian 13 Trixie**, for the
Pi Zero 2 W. The Lite image is suited to a headless player. In Raspberry Pi
Imager, select the Pi Zero 2 W and the Lite image. Set a hostname, create
a user, configure Wi-Fi and enable SSH before writing the microSD card.
Use a 2.4 GHz Wi-Fi network for the Zero 2 W.

[Raspberry Pi OS downloads](https://www.raspberrypi.com/software/operating-systems/) ·
[Raspberry Pi Imager setup](https://www.raspberrypi.com/documentation/computers/imager.html)

## Setup

1. With the Pi powered off, wire the arcade switch's **COM** to ground
   (physical pin **6**) and **NO** to BCM GPIO **17** (physical pin **11**).
   Use the switch contacts. The Pi provides an internal pull-up.
2. Boot the Pi and SSH in as the user you configured in Imager. Use the
   Pi's IP address if the hostname does not resolve.

   ```bash
   ssh YOUR_PI_USER@bedside-player.local
   ```

   Copy the repository files to the Pi, or clone over HTTPS from your SSH
   session if the Pi has access to the repo.

   ```bash
   sudo apt update
   sudo apt install -y git bluez
   git clone https://github.com/frobobbo/bedside-player.git
   cd bedside-player
   sudo systemctl enable --now bluetooth
   ```

3. Put the earbuds in pairing mode, then run:

   ```text
   bluetoothctl
   power on
   scan on
   ```

   When the earbuds appear, copy their Bluetooth address.
4. Exit the Bluetooth prompt with `quit` and run the installer. Replace
   both example values with your actual NFS export and Bluetooth address:

   ```bash
   bash install.sh 192.168.15.20:/export/TV AA:BB:CC:DD:EE:FF
   ```

   Use the NFS export path as the Pi sees it. The installer configures a
   read-only automount and enables the player at boot through systemd user
   lingering. Port 8080 is available on the local network without login.
   Keep it on a trusted LAN and leave it off internet port forwards.
5. Put the earbuds back in pairing mode and run the following in
   `bluetoothctl`. Wait for the earbuds to appear after `scan on`, then
   substitute their address:

   ```text
   power on
   scan on
   pair AA:BB:CC:DD:EE:FF
   trust AA:BB:CC:DD:EE:FF
   connect AA:BB:CC:DD:EE:FF
   quit
   ```

6. Reboot if the installer added the GPIO group. Visit
   `http://<pi-ip>:8080`, check the show folders, and choose **Save rotation**.
   Take the earbuds out of the case and press the button.

   To confirm the player started after a reboot, run
   `systemctl --user status bedside-player` from your Pi user's SSH session.

## How the rotation works

Organize the share with one top-level folder per show. Season folders are
optional. The player searches each chosen folder recursively and sorts by
show, season folder and filename with numeric ordering. It finishes one
show's files before moving to the next, then loops. Use filenames such as
`S01E01.mkv` for predictable order. MKV and MP4 work directly, with video
decoding disabled. Common audio formats are also supported.

Press again to stop and bookmark the current position. The default 45-minute
sleep timer also stops and bookmarks playback. The next press resumes the
current episode if it is still in the rotation. Folder changes apply on the
next start. The player waits up to about 25 seconds for its configured earbuds,
and stops if their audio sink disappears. If the earbuds reconnect to a phone
first, disconnect them there or dedicate the pair to the player.

Edit `~/.config/bedside-player/config.json` to change the port, volume
(percent), GPIO, earbuds or sleep timer. Set `sleep_minutes` to `0` for
continuous playback. Apply changes with
`systemctl --user restart bedside-player`.

## Troubleshooting

| Check | Command |
|---|---|
| NFS mount and show folders | `ls /mnt/bedside` |
| Bluetooth audio sink | `pactl list short sinks` |
| Player log | `journalctl --user -u bedside-player -f` |
| NFS mount log | `sudo journalctl -u mnt-bedside.mount -b` |

If the share mounts but folders are missing or inaccessible, check export
permissions and the Pi user's read and directory traversal access. If Bluetooth
connects without an audio sink, check that the earbuds are in Bluetooth audio
mode and that PipeWire and WirePlumber are running under the same Pi user as
the player. The setup is intended for a dedicated headless Pi.
