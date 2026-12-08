import re
import subprocess


DEVICE_LINE = re.compile(r"Device ((?:[0-9A-F]{2}:){5}[0-9A-F]{2}) (.+)", re.IGNORECASE)


def bluetoothctl(*command, timeout=5, check=True):
    return subprocess.run(
        ["bluetoothctl", "--agent", "NoInputNoOutput", "--timeout", str(timeout), *command],
        stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace",
        timeout=timeout + 3, check=check,
    ).stdout


def scan_devices():
    bluetoothctl("power", "on")
    # Discovery ends when this bluetoothctl client disconnects. The
    # timed scan can exit nonzero after successfully discovering devices.
    bluetoothctl("scan", "on", timeout=8, check=False)
    devices = {}
    for line in bluetoothctl("devices").splitlines():
        match = DEVICE_LINE.fullmatch(line.strip())
        if match:
            address, name = match.groups()
            devices[address.upper()] = name
    return dict(sorted(devices.items(), key=lambda entry: (entry[1].casefold(), entry[0])))


def pair_device(address):
    def has_property(name):
        info = bluetoothctl("info", address, check=False)
        return any(line.strip() == f"{name}: yes" for line in info.splitlines())

    if not has_property("Paired"):
        bluetoothctl("pair", address, timeout=25, check=False)
        if not has_property("Paired"):
            raise RuntimeError("Pairing failed. Put the earbuds in pairing mode and scan again.")
    bluetoothctl("trust", address, check=False)
    if not has_property("Trusted"):
        raise RuntimeError("The Pi could not trust the device. Try pairing again.")
