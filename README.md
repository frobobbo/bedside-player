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

3. Run the installer with your actual NFS export:

   ```bash
   bash install.sh 192.168.15.20:/export/TV
   ```

   Use the NFS export path as the Pi sees it. The installer configures a
   read-only automount and enables the player at boot through systemd user
   lingering. The web interface lets anyone who can reach port 8080
   select shows and pair a nearby device, so keep it on a trusted LAN
   and leave it off internet port forwards.
4. Reboot if the installer added the GPIO group. Visit
   `http://<pi-ip>:8080` and put the earbuds in pairing mode. Under
   **Settings → Bluetooth earbuds**, click **Scan for earbuds**, wait for the scan
   to finish, select your earbuds by name, and click **Pair and use earbuds**.
   The player saves the selection and uses it the next time playback starts.
5. Open **Shows**, check the folders, and choose **Save rotation**. Take the
   earbuds out of the case and press the arcade button or click **Play** on
   **Settings**.
   Click **Stop** to stop playback or cancel a pending earbud connection.

   To confirm the player started after a reboot, run
   `systemctl --user status bedside-player` from your Pi user's SSH session.

### Upgrade an existing installation

Copy or pull the updated project files to the Pi and rerun the installer
with the same NFS export. It keeps existing settings and show selections.
If you previously configured an earbuds address manually, it remains the
default until you choose earbuds in the web interface.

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

Use **Settings → Playback settings** to save the volume (0–100%) and sleep
timer (0–1440 minutes). Volume changes are sent to the current episode and
used at the next start. Timer changes take effect the next time you start
playback. Set the timer to zero for continuous playback. Web settings are
saved across restarts and override the corresponding defaults in
`~/.config/bedside-player/config.json`. Edit that file for the port or GPIO
and apply those changes with `systemctl --user restart bedside-player`.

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
