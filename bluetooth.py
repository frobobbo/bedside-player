import re
import subprocess
import time


MAC = re.compile(r"(?:[0-9A-F]{2}:){5}[0-9A-F]{2}", re.IGNORECASE)
BLUEZ = "org.bluez"
ADAPTER = f"{BLUEZ}.Adapter1"
DEVICE = f"{BLUEZ}.Device1"


def bluetoothctl(*command, timeout=5, check=True):
    return subprocess.run(
        ["bluetoothctl", "--agent", "NoInputNoOutput", "--timeout", str(timeout), *command],
        stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace",
        timeout=timeout + 3, check=check,
    ).stdout


def scan_devices():
    try:
        import dbus
    except ImportError as error:
        raise RuntimeError("Install python3-dbus on the Pi, then scan again.") from error

    # Keep the discovery client connected while collecting results.
    bus = None
    try:
        bus = dbus.SystemBus(private=True)
        manager = dbus.Interface(bus.get_object(BLUEZ, "/"), "org.freedesktop.DBus.ObjectManager")
        objects = manager.GetManagedObjects(timeout=5)
        adapter_path = next((path for path, interfaces in sorted(objects.items())
                             if ADAPTER in interfaces), None)
        if adapter_path is None:
            raise RuntimeError("No Bluetooth adapter found on the Pi. Check the Bluetooth service and rfkill.")
        proxy = bus.get_object(BLUEZ, adapter_path)
        if not objects[adapter_path][ADAPTER].get("Powered"):
            dbus.Interface(proxy, "org.freedesktop.DBus.Properties").Set(
                ADAPTER, "Powered", dbus.Boolean(True), timeout=5)
        adapter = dbus.Interface(proxy, ADAPTER)
        adapter.SetDiscoveryFilter({"Transport": "auto"}, timeout=5)
        adapter.StartDiscovery(timeout=5)
        time.sleep(15)
        devices = {}
        for interfaces in manager.GetManagedObjects(timeout=5).values():
            device = interfaces.get(DEVICE, {})
            address = str(device.get("Address", "")).upper()
            if device.get("Adapter") == adapter_path and MAC.fullmatch(address):
                devices[address] = str(device.get("Alias") or device.get("Name") or address)
    except dbus.DBusException as error:
        raise RuntimeError(f"Bluetooth scan failed: {error.get_dbus_message()}") from error
    finally:
        if bus is not None:
            bus.close()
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
