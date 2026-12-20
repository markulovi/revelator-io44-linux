"""Route volume keys to the io44 headphones or the desktop's default sink."""
import argparse
import fcntl
import json
import os
import subprocess
import sys
from pathlib import Path

from PyQt6.QtCore import QCoreApplication, QObject, pyqtSlot
from PyQt6.QtDBus import QDBusConnection, QDBusMessage

from revelator_usb import RevelatorIO44

SERVICE = "io.github.RevelatorIO44.Volume"
PATH = "/Volume"


def host_environment():
    """Keep PyInstaller's bundled libraries out of host audio commands."""
    env = os.environ.copy()
    if getattr(sys, "frozen", False):
        original = env.pop("LD_LIBRARY_PATH_ORIG", None)
        if original is None:
            env.pop("LD_LIBRARY_PATH", None)
        else:
            env["LD_LIBRARY_PATH"] = original
        # PyInstaller can point host Qt tools at bundled plugins.
        for key in ("QT_PLUGIN_PATH", "QML2_IMPORT_PATH"):
            if sys._MEIPASS in env.get(key, ""):
                env.pop(key)
    return env


def is_revelator_default():
    default = subprocess.check_output(["pactl", "get-default-sink"], text=True, env=host_environment()).strip()
    sinks = json.loads(subprocess.check_output(["pactl", "-f", "json", "list", "sinks"], env=host_environment()))
    for sink in sinks:
        if sink["name"] == default:
            props = sink["properties"]
            return (int(props.get("device.vendor.id", "0"), 16) == RevelatorIO44.VID
                    and int(props.get("device.product.id", "0"), 16) == RevelatorIO44.PID)
    raise RuntimeError("Default audio output unavailable")


def desktop_volume(direction):
    action = "increase_volume" if direction == "up" else "decrease_volume"
    try:
        subprocess.run(["qdbus6", "org.kde.kglobalaccel", "/component/kmix",
                        "org.kde.kglobalaccel.Component.invokeShortcut", action],
                       env=host_environment(), check=True, stderr=subprocess.DEVNULL)
    except (FileNotFoundError, subprocess.CalledProcessError):
        step = "5%+" if direction == "up" else "5%-"
        subprocess.run(["wpctl", "set-volume", "-l", "1.0", "@DEFAULT_AUDIO_SINK@", step],
                       env=host_environment(), check=True)


class VolumeService(QObject):
    """Handle key presses through the GUI's already claimed USB interface."""
    def __init__(self, hw):
        super().__init__()
        self.hw = hw

    @pyqtSlot(int, result=int)
    def step(self, delta):
        if delta not in (-2, 2) or not self.hw.connected:
            return -1
        try:
            return self.hw.adjust_phones(delta)
        except Exception as exc:
            print(f"Headphone volume: {exc}", file=sys.stderr)
            return -1

    def register(self):
        bus = QDBusConnection.sessionBus()
        if bus.registerObject(PATH, self, QDBusConnection.RegisterOption.ExportAllSlots):
            if not bus.registerService(SERVICE):
                bus.unregisterObject(PATH)


def headphones(delta):
    bus = QDBusConnection.sessionBus()
    if bus.isConnected() and bus.interface().isServiceRegistered(SERVICE).value():
        message = QDBusMessage.createMethodCall(SERVICE, PATH, "", "step")
        message.setArguments([delta])
        reply = bus.call(message, timeout=1500)
        if reply.type() == QDBusMessage.MessageType.ErrorMessage:
            raise RuntimeError(reply.errorMessage())
        return reply.arguments()[0]

    # Short-lived helpers must not replay mixer presets or start polling.
    hw = RevelatorIO44()
    try:
        hw.open_control_interface()
        return hw.adjust_phones(delta)
    finally:
        hw.disconnect()


def main(argv=None, *, prog=None):
    parser = argparse.ArgumentParser(prog=prog, description=__doc__)
    parser.add_argument("direction", choices=("up", "down", "check"))
    args = parser.parse_args(argv)
    app = QCoreApplication(sys.argv)
    try:
        # Serialize bursts of key repeats, including standalone USB access.
        runtime = Path(os.environ.get("XDG_RUNTIME_DIR", Path.home() / ".config/revelator_io44"))
        runtime.mkdir(parents=True, exist_ok=True)
        with (runtime / "revelator-volume.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            selected = is_revelator_default()
            if args.direction == "check":
                print("Revelator io44 headphones" if selected else "Desktop volume")
            elif selected:
                level = headphones(2 if args.direction == "up" else -2)
                if level < 0:
                    raise RuntimeError("Could not adjust io44 headphones")
                print(f"Headphones: {level}%")
            else:
                desktop_volume(args.direction)
    except (OSError, RuntimeError, subprocess.CalledProcessError, ValueError) as exc:
        parser.exit(1, f"revelator-volume: {exc}\n")


if __name__ == "__main__":
    main()
