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

## Wiring diagram

Shut down the Pi and unplug it before connecting the switch or LED.
Use the physical pin numbers on the 40-pin header when wiring. In the
software settings, GPIO numbers use BCM numbering.

![Raspberry Pi 40-pin header pinout showing physical pin positions and BCM GPIO numbers](docs/raspberry-pi-pinout.webp)

```mermaid
flowchart TB
    Supply["5 V Micro-USB supply"] -->|PWR IN| Pi["Raspberry Pi Zero 2 W"]
    Pi ---|Pin 15 · BCM 22| Switch["Arcade switch · NO to COM"]
    Switch --- ButtonGround["Pi pin 6 · Ground"]
    Pi -->|Pin 16 · BCM 23| Resistor["470 Ω resistor"]
    Resistor --> LED["Status LED · anode to cathode"]
    LED --- LEDGround["Pi pin 14 · Ground"]
    Pi -.->|Bluetooth audio| Earbuds["Sleep A20 earbuds"]
    Pi -.->|Wi-Fi · NFS| NAS["NAS with TV files"]
    Phone["Phone or PC browser"] -.->|Local network · port 8080| Pi
    Charger["USB charger"] -->|USB-C| Case["Sleep A20 charging case"]
```

| Circuit | Pi connection | Other end |
|---|---|---|
| Arcade button signal | Physical pin **15** (BCM **22**) | Switch **NO** |
| Arcade button return | Physical pin **6** (GND) | Switch **COM** |
| Status LED signal | Physical pin **16** (BCM **23**) | **470 Ω resistor** in series with the LED **anode** (long leg) |
| Status LED return | Physical pin **14** (GND) | LED **cathode** (short leg) |
| Pi power | Micro-USB port marked **PWR IN** | 5 V Micro-USB power supply |

The arcade switch uses the Pi's internal pull-up, so it only needs the
two wires above. Leave **NC** and any separate lamp terminals disconnected.
If your Pi has an unpopulated GPIO header, install a compatible 40-pin
header before attaching wires. The Sleep A20 charging case uses its own
USB-C cable and has no electrical connection to the Pi.

[Raspberry Pi GPIO pinout](https://pip-assets.raspberrypi.com/categories/685-app-notes-guides-whitepapers/documents/RP-006553-WP-2-A%20history%20of%20GPIO%20usage%20on%20Raspberry%20Pi%20devices%2C%20and%20current%20best%20practices.pdf#page=6) ·
[Raspberry Pi Zero 2 W specification](https://www.raspberrypi.com/products/raspberry-pi-zero-2-w/)

## Setup

1. With the Pi powered off, wire the arcade switch's **COM** to ground
   (physical pin **6**) and **NO** to BCM GPIO **22** (physical pin **15**).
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

Run the updater on the Pi as the same user who installed Bedside Player.
If your checkout predates the updater, pull once to get it.

```bash
cd ~/bedside-player
git pull --ff-only   # First time only, if update.sh is missing
bash update.sh
```

The script reads the NFS export from the existing systemd mount, pulls the
tracked Git branch with a fast-forward only, runs the updated installer,
and checks that the user service is active. It stops on tracked local
changes, a missing upstream, or an unrecognized mount. The installer
restarts playback services, so finish listening before running it. Your
settings, show rotation, saved bookmarks, and Bluetooth pairings are kept.
If you installed from copied files, use a Git clone or rerun the installer
from the updated files with the same NFS export.

For later app updates, open **Settings → Software update** and click
**Update Bedside Player**. This button is available after installing from
a Git clone and uses that checkout's configured upstream. It updates
the app and its user service without sudo. Use `bash update.sh` for
updates that also need system packages or system-level configuration.
The web update restarts playback. Refresh Settings to see the result.
If it fails, run `journalctl --user -u bedside-player-update.service -n 40 --no-pager`
on the Pi. Anyone who can access this LAN web interface can start an update.

### Version and daily update checks

The installed version appears below the Bedside Player title. On a Git-based
installation, a user systemd timer checks the configured upstream each day
and shortly after installation. **Settings → Software update** shows the result
and the last check time. Checks fetch Git metadata without installing updates.
The Update button is enabled only after a successful check finds an update.
If a commit is available with the same version number, the page shows its
short Git revision instead. Increment `VERSION` when publishing a new release.

To check immediately or inspect the schedule on the Pi:

```bash
systemctl --user start bedside-player-update-check.service
systemctl --user list-timers bedside-player-update-check.timer
journalctl --user -u bedside-player-update-check.service -n 40 --no-pager
```

## Optional Bluetooth connection LED

Wire a plain LED and resistor as shown in the [wiring diagram](#wiring-diagram).
New installations set `"gpio": 22` and `"connection_led_gpio": 23`.
Updates preserve existing GPIO settings. To move both wires on an existing
installation, shut down and unplug the Pi before rewiring. After booting,
set those two values in `~/.config/bedside-player/config.json` and run
`systemctl --user restart bedside-player`. Set `"connection_led_gpio": null`
to disable the LED.

The LED lights when the selected earbuds have a Bluetooth audio output on
the Pi, even with playback stopped. It turns off when that output disappears.

## How the rotation works

### Daily local downloads

Bedside Player downloads three episodes to the Pi every day at **noon
Eastern**, starting with the saved episode and including the two after it.
If fewer than three episodes are selected, it downloads only the available
episodes. The timer catches up after a missed run when the Pi comes back
online. When the player service starts, it also checks that three episodes
are available from the saved position (or all available episodes if the
rotation is shorter). If files are missing, it queues a download in the
background so the web interface can start immediately. Set
`"download_on_startup": false` to keep only the daily schedule.

Play reads from the downloaded files, so the NAS does not need to be
reachable while listening. After the last downloaded episode ends, the
next episode is saved as the starting point for the next download.
Existing mpv bookmarks for the same files are carried over when first
playing the local copy.

After changing the Shows selection, wait for the next download or start it
immediately from the Pi as the Bedside Player user:

```bash
systemctl --user start --no-block bedside-player-cache.service
systemctl --user list-timers bedside-player-cache.timer
sudo journalctl -b _SYSTEMD_USER_UNIT=bedside-player-cache.service -n 40 --no-pager
```

Downloads live in `~/.local/state/bedside-player/episodes`. The Pi needs
enough free space for the incoming files alongside its previous copies,
plus a 512 MiB reserve. A failed download leaves the previous cache
available. Set `"local_playback": false` in the config and restart the
player to stream directly from the NAS again.

The download service checks disk usage before and after refreshing the cache.
At 80% usage or higher, it deletes older cached episodes first, based on
file modification time, until usage drops below 80% or only protected files
remain. It preserves the downloaded rotation and never touches the NAS.
Run cleanup manually without downloading episodes with this command.

```bash
python3 ~/.local/share/bedside-player/episode-cache.py --cleanup-only ~/.config/bedside-player/config.json
```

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
permissions and the Pi user's read and directory traversal access.

### Playback buffering and debug logs

With local playback disabled, Bedside Player enables mpv read-ahead even when NFS files appear as local
paths. It targets 15 seconds of buffered media, with a 24 MiB forward
cache cap and up to 4 MiB for recent data. Playback starts after up to two
seconds of media is buffered. A slow network can take longer to supply
that data.

To change these settings, add or edit the following keys in
`~/.config/bedside-player/config.json`. Use `0` to disable the buffer.

```json
{
  "network_buffer_seconds": 15,
  "debug_logging": true
}
```

Keep your other config keys. Restart Bedside Player and follow the log
while reproducing the issue:

```bash
systemctl --user restart bedside-player
journalctl --user -u bedside-player -f
```

Debug logging includes episode paths, the selected audio output, and
mpv messages about buffering and playback. Set `debug_logging` back to
`false` and restart the service after troubleshooting.

### Bluetooth scan fails or finds no devices

Put the earbuds in pairing mode before starting a scan. Disconnect them from
your phone if it reconnects first. In **Settings → Bluetooth earbuds**, allow
about 15 seconds for the web scan. If it fails, check the adapter on the Pi:

```bash
rfkill list bluetooth
bluetoothctl show
```

If you see `Soft blocked: yes` or `PowerState: off-blocked`, unblock Bluetooth
and turn it on. A hard block must be cleared at the hardware or platform level.

```bash
sudo rfkill unblock bluetooth
bluetoothctl power on
rfkill list bluetooth
bluetoothctl show | grep -E 'Powered:|PowerState:'
```

Once the adapter shows `Powered: yes`, rescan. If the adapter is missing,
check that the Bluetooth service is running. These commands also help
diagnose `org.bluez.Error.NotReady` and generic scan errors:

```bash
systemctl status bluetooth --no-pager
sudo journalctl -u bluetooth -b -n 40 --no-pager
bluetoothctl --timeout 20 scan bredr
bluetoothctl devices
```

If the Classic scan finds the earbuds but the web scan doesn't, verify that
you've installed the latest code and inspect the player log. If the page
reports that `python3-dbus` is missing, rerun the installer to add it.

### Devices appear as MAC addresses or with an unexpected name

BlueZ can only display the device name or local alias it has learned. While
the earbuds are in pairing mode, use a Classic scan and inspect the relevant
address. Substitute the actual MAC address for the example below.

```bash
bluetoothctl --timeout 25 scan bredr
bluetoothctl info AA:BB:CC:DD:EE:FF
```

Look for `Name`, `Alias`, and the `Audio Sink` UUID. UUIDs can be missing
until service discovery completes. If AirPods show a `- Find My` entry,
look for the regular AirPods entry in the Classic scan. Enter AirPods pairing
mode with the case open and the status light flashing white. The exact
button or tap gesture depends on the model.

To rename your AirPods across your Apple devices, connect them to your
iPhone and open **Settings → Bluetooth → ⓘ → Name**. To change the name
on the Pi only, set a BlueZ alias on the confirmed audio device, then rescan
in the web app. Use the Pi's adapter path and a MAC with underscores.

```bash
sudo busctl set-property org.bluez /org/bluez/hci0/dev_AA_BB_CC_DD_EE_FF \
  org.bluez.Device1 Alias s "Bedside AirPods"
```

[Apple pairing instructions](https://support.apple.com/guide/airpods/pair-airpods-with-a-non-apple-device-dev499c9718b/web) ·
[Apple renaming instructions](https://support.apple.com/guide/airpods/rename-your-airpods-deva392f031a/web)

### Pairing fails with `AuthenticationFailed`

Use the audio device address, put the earbuds back in pairing mode, and
leave the interactive pairing agent running. Enter these commands in
`bluetoothctl`. Replace the example address after the scan finds your earbuds.
Wait for pairing to succeed before running `trust` and `connect`.

```text
agent NoInputNoOutput
default-agent
scan bredr
info AA:BB:CC:DD:EE:FF
pair AA:BB:CC:DD:EE:FF
trust AA:BB:CC:DD:EE:FF
connect AA:BB:CC:DD:EE:FF
scan off
quit
```

Rescan in Bedside Player and select that same address with **Pair and use
earbuds**. If the Pi already has a stale pairing for your confirmed audio
device, `bluetoothctl remove AA:BB:CC:DD:EE:FF` removes that Pi pairing
so you can pair again. Try this after confirming the address.

### Pairing succeeds but playback waits for earbuds

Take the earbuds out of the case, check the selected address in **Settings**,
and make sure they aren't connected to your phone. Run these checks as the
Pi user who runs Bedside Player, without `sudo`:

```bash
bluetoothctl info AA:BB:CC:DD:EE:FF
pactl list short sinks
systemctl --user status pipewire pipewire-pulse wireplumber --no-pager
journalctl --user -u bedside-player -b -n 50 --no-pager
```

Look for `Connected: yes` and a `bluez_output.*` or `bluez_sink.*` entry
for that address. If Bluetooth connects without a sink, check that the
earbuds support the Bluetooth audio profile and that PipeWire and
WirePlumber are running under the same user as the player. A short delay
while the earbuds connect is expected. If audio remains choppy after the
first few seconds, test with the earbuds closer to the Pi and check the same
logs for disconnects.
