"""Ubuntu GNOME Wayland display mapping and Linux uinput touch events."""

import fcntl
import struct
from pathlib import Path

from gi.repository import Gio, GLib

from mtouch import MAX_CONTACTS

ABS_X, ABS_Y = 0, 1
ABS_MT_SLOT = 0x2F
ABS_MT_POSITION_X, ABS_MT_POSITION_Y = 0x35, 0x36
ABS_MT_TRACKING_ID = 0x39
EV_KEY, EV_ABS = 1, 3
BTN_TOUCH = 330


class Touchscreen:
    """Linux type B touchscreen with a compatibility pointer for the oldest contact."""

    def __init__(self, output, monitor):
        self.output = output
        self.slots = {}
        self.limits = monitor.get_width_mm() * 10, monitor.get_height_mm() * 10
        # UI_SET_EVBIT, UI_SET_KEYBIT, UI_SET_PROPBIT
        fcntl.ioctl(output, 0x40045564, EV_KEY)
        fcntl.ioctl(output, 0x40045564, EV_ABS)
        fcntl.ioctl(output, 0x40045565, BTN_TOUCH)
        fcntl.ioctl(output, 0x4004556E, 1)  # INPUT_PROP_DIRECT
        setup = struct.pack("HHHH80sI", 3, 0x0547, 0x2001, 1, b"TouchPlanet MTouch2", 0)
        fcntl.ioctl(output, 0x405C5503, setup)  # UI_DEV_SETUP
        width, height = self.limits
        axes = (
            (ABS_X, width, 10), (ABS_Y, height, 10),
            (ABS_MT_SLOT, MAX_CONTACTS - 1, 0), (ABS_MT_TRACKING_ID, 65535, 0),
            (ABS_MT_POSITION_X, width, 10), (ABS_MT_POSITION_Y, height, 10),
        )
        for axis, limit, resolution in axes:
            info = struct.pack("H2xiiiiii", axis, 0, 0, limit, 0, 0, resolution)
            fcntl.ioctl(output, 0x401C5504, info)  # UI_ABS_SETUP
        fcntl.ioctl(output, 0x5501)  # UI_DEV_CREATE
        name = fcntl.ioctl(output, 0x8040552C, bytes(64)).split(b"\0")[0].decode()
        event = next((Path("/sys/class/input") / name).glob("event*"))
        self.node = "/dev/input/" + event.name
        print("Virtual touchscreen", self.node)

    def mapped_to(self, monitor):
        bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        service = "org.gnome.Mutter.InputMapping"
        reply = bus.call_sync(service, "/org/gnome/Mutter/InputMapping", service,
                              "GetDeviceMapping", GLib.Variant("(o)", (self.node,)),
                              None, 0, 1000)
        rect = monitor.get_geometry()
        return reply.unpack()[0] == (rect.x, rect.y, rect.width, rect.height)

    def send(self, positions):
        if not positions and not self.slots:
            return
        events = [(EV_KEY, BTN_TOUCH, int(bool(positions)))]
        for contact in self.slots.keys() - positions.keys():
            events.append((EV_ABS, ABS_MT_SLOT, self.slots.pop(contact)))
            events.append((EV_ABS, ABS_MT_TRACKING_ID, -1))

        for contact, point in positions.items():
            new = contact not in self.slots
            if new:
                self.slots[contact] = next(i for i in range(MAX_CONTACTS)
                                           if i not in self.slots.values())
            events.append((EV_ABS, ABS_MT_SLOT, self.slots[contact]))
            if new:
                events.append((EV_ABS, ABS_MT_TRACKING_ID, contact))
            x, y = (round(max(0, min(1, pos)) * limit) for pos, limit in zip(point, self.limits))
            events.append((EV_ABS, ABS_MT_POSITION_X, x))
            events.append((EV_ABS, ABS_MT_POSITION_Y, y))
            if contact == next(iter(self.slots)):
                events.extend(((EV_ABS, ABS_X, x), (EV_ABS, ABS_Y, y)))
        events.append((0, 0, 0))  # SYN_REPORT
        self.output.write(b"".join(struct.pack("llHHi", 0, 0, *e) for e in events))

    def activate(self, monitor):
        try:
            mapped = self.mapped_to(monitor)
        except GLib.Error as error:
            raise RuntimeError("Could not confirm the GNOME display mapping.") from error
        if not mapped:
            raise RuntimeError("GNOME mapped touch to a different screen.")
