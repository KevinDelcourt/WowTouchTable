"""Quartz mouse control and local TUIO 1.1 output for macOS table apps."""

import ctypes as ct
import socket
import struct
import time


class Point(ct.Structure):
    _fields_ = [("x", ct.c_double), ("y", ct.c_double)]


class Rect(ct.Structure):
    _fields_ = [("origin", Point), ("width", ct.c_double), ("height", ct.c_double)]


def core_graphics():
    cg = ct.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
    cg.CGGetActiveDisplayList.argtypes = [ct.c_uint32, ct.POINTER(ct.c_uint32),
                                          ct.POINTER(ct.c_uint32)]
    cg.CGDisplayUnitNumber.argtypes = [ct.c_uint32]
    cg.CGDisplayUnitNumber.restype = ct.c_uint32
    cg.CGDisplayBounds.argtypes = [ct.c_uint32]
    cg.CGDisplayBounds.restype = Rect
    cg.CGPreflightPostEventAccess.restype = ct.c_bool
    cg.CGRequestPostEventAccess.restype = ct.c_bool
    cg.CGEventCreateMouseEvent.argtypes = [ct.c_void_p, ct.c_uint32, Point, ct.c_uint32]
    cg.CGEventCreateMouseEvent.restype = ct.c_void_p
    cg.CGEventPost.argtypes = [ct.c_uint32, ct.c_void_p]
    cg.CGEventPost.restype = None
    return cg


class MacMouse:
    """Keep the initial finger in control until the hand lifts."""

    def __init__(self):
        self.cg = core_graphics()
        cf = ct.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        self.release = cf.CFRelease
        self.release.argtypes = [ct.c_void_p]
        self.release.restype = None
        self.primary = None
        self.wait_for_lift = False

    def activate(self, monitor):
        if not self.cg.CGPreflightPostEventAccess() and not self.cg.CGRequestPostEventAccess():
            raise RuntimeError("Allow Accessibility access in System Settings, then restart the driver.")
        # The GTK macOS backend identifies NSScreens as unit-<CGDisplayUnitNumber>.
        # Quartz positions are relative to the main display, including negative origins.
        displays = (ct.c_uint32 * 32)()
        count = ct.c_uint32()
        if self.cg.CGGetActiveDisplayList(len(displays), displays, ct.byref(count)):
            raise RuntimeError("Cannot enumerate macOS displays.")
        for screen in displays[:count.value]:
            if monitor.get_connector() == f"unit-{self.cg.CGDisplayUnitNumber(screen)}":
                self.bounds = self.cg.CGDisplayBounds(screen)
                return
        raise RuntimeError("Cannot match the table to a Quartz display. Check GTK and restart.")

    def _post(self, kind, location):
        event = self.cg.CGEventCreateMouseEvent(None, kind, location, 0)
        if not event:
            raise RuntimeError("Could not create a Quartz mouse event.")
        try:
            self.cg.CGEventPost(0, event)  # kCGHIDEventTap
        finally:
            self.release(event)

    def send(self, positions):
        if self.primary is not None and self.primary not in positions:
            self._post(2, self.last)  # kCGEventLeftMouseUp
            self.primary = None
            self.wait_for_lift = True
        if not positions:
            self.wait_for_lift = False
            return
        if self.wait_for_lift:
            return
        first = self.primary is None
        contact = next(iter(positions)) if first else self.primary
        x, y = positions[contact]
        rect = self.bounds
        location = Point(rect.origin.x + x * (rect.width - 1), rect.origin.y + y * (rect.height - 1))
        if not first and abs(location.x - self.last.x) < 2 and abs(location.y - self.last.y) < 2:
            return
        # kCGEventLeftMouseDown / kCGEventLeftMouseDragged
        self._post(1 if first else 6, location)
        self.primary = contact
        self.last = location


def osc_string(value):
    data = value.encode("ascii") + b"\0"
    return data + bytes(-len(data) % 4)


def cursor_message(command, types, payload):
    data = osc_string("/tuio/2Dcur") + osc_string(",s" + types) + osc_string(command) + payload
    return struct.pack(">I", len(data)) + data


class Tuio:
    """Send one OSC bundle per scan, including contact releases, over loopback."""

    def __init__(self):
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sequence = 0
        self.previous = {}
        self.last_time = 0

    def send(self, positions):
        now = time.monotonic()
        if not positions and not self.previous and now - self.last_time < 1:
            return
        elapsed = max(now - self.last_time, 0.000001)
        tags = "i" * len(positions)
        bundle = bytearray(b"#bundle\0" + struct.pack(">Q", 1))
        bundle += cursor_message("alive", tags, struct.pack(">" + tags, *positions))
        for contact, (x, y) in positions.items():
            px, py = self.previous.get(contact, (x, y))
            vx, vy = (x - px) / elapsed, (y - py) / elapsed
            payload = struct.pack(">ifffff", contact, x, y, vx, vy, 0.0)
            bundle += cursor_message("set", "ifffff", payload)
        bundle += cursor_message("fseq", "i", struct.pack(">i", self.sequence))
        self.socket.sendto(bundle, ("127.0.0.1", 3333))
        self.previous = positions
        self.last_time = now
        self.sequence = (self.sequence + 1) % (2 ** 31)
