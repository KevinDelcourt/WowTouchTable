"""Windows desktop touch injection with one pointer per tracked contact."""

import ctypes as ct
import os
import time

from mtouch import MAX_CONTACTS

UINT = ct.c_uint32
LONG = ct.c_int32
PT_TOUCH = 2
IN_RANGE = 0x0002
IN_CONTACT = 0x0004
DOWN = 0x10000
UPDATE = 0x20000
UP = 0x40000
ERROR_NOT_READY = 21


class Point(ct.Structure):
    _fields_ = [("x", LONG), ("y", LONG)]


class Rect(ct.Structure):
    _fields_ = [("left", LONG), ("top", LONG), ("right", LONG), ("bottom", LONG)]


class MonitorInfo(ct.Structure):
    _fields_ = [("size", UINT), ("monitor", Rect), ("work", Rect), ("flags", UINT)]


# winuser.h. Handles are pointer-sized, including the unused target HWND.
class PointerInfo(ct.Structure):
    _fields_ = [
        ("pointerType", UINT), ("pointerId", UINT), ("frameId", UINT),
        ("pointerFlags", UINT), ("sourceDevice", ct.c_void_p), ("hwndTarget", ct.c_void_p),
        ("ptPixelLocation", Point), ("ptHimetricLocation", Point),
        ("ptPixelLocationRaw", Point), ("ptHimetricLocationRaw", Point),
        ("dwTime", UINT), ("historyCount", UINT), ("InputData", LONG),
        ("dwKeyStates", UINT), ("PerformanceCount", ct.c_uint64), ("ButtonChangeType", UINT),
    ]


class TouchInfo(ct.Structure):
    _fields_ = [
        ("pointerInfo", PointerInfo), ("touchFlags", UINT), ("touchMask", UINT),
        ("rcContact", Rect), ("rcContactRaw", Rect), ("orientation", UINT), ("pressure", UINT),
    ]


def user32():
    api = ct.WinDLL("user32", use_last_error=True)
    api.GetForegroundWindow.restype = ct.c_void_p
    api.GetWindowThreadProcessId.argtypes = [ct.c_void_p, ct.POINTER(UINT)]
    api.MonitorFromWindow.argtypes = [ct.c_void_p, UINT]
    api.MonitorFromWindow.restype = ct.c_void_p
    api.GetMonitorInfoW.argtypes = [ct.c_void_p, ct.POINTER(MonitorInfo)]
    api.InitializeTouchInjection.argtypes = [UINT, UINT]
    api.InjectTouchInput.argtypes = [UINT, ct.POINTER(TouchInfo)]
    return api


class WindowsTouch:
    def __init__(self):
        self.api = user32()
        self.active = {}

    def activate(self, monitor):
        # GTK's logical pixels can differ from the desktop pixels required
        # by InjectTouchInput. Use the native monitor under the focused test.
        window = self.api.GetForegroundWindow()
        pid = UINT()
        self.api.GetWindowThreadProcessId(window, ct.byref(pid))
        if pid.value != os.getpid():
            raise RuntimeError("Focus the table window and press Enter again.")
        screen = self.api.MonitorFromWindow(window, 0)
        info = MonitorInfo(ct.sizeof(MonitorInfo))
        if not screen or not self.api.GetMonitorInfoW(screen, ct.byref(info)):
            raise ct.WinError(ct.get_last_error())
        self.bounds = info.monitor
        if not self.api.InitializeTouchInjection(MAX_CONTACTS, 1):
            raise ct.WinError(ct.get_last_error())

    def _inject(self, contacts):
        frame = (TouchInfo * len(contacts))()
        for item, (pointer, flags, location) in zip(frame, contacts):
            item.pointerInfo.pointerType = PT_TOUCH
            item.pointerInfo.pointerId = pointer
            item.pointerInfo.pointerFlags = flags
            item.pointerInfo.ptPixelLocation = location
        for attempt in range(3):
            if self.api.InjectTouchInput(len(frame), frame):
                return
            error = ct.get_last_error()
            if error != ERROR_NOT_READY or attempt == 2:
                raise ct.WinError(error)
            time.sleep(0.001)

    def send(self, positions):
        if not self.active and not positions:
            return
        rect = self.bounds
        pixels = {
            contact: Point(rect.left + round(x * (rect.right - rect.left - 1)),
                           rect.top + round(y * (rect.bottom - rect.top - 1)))
            for contact, (x, y) in positions.items()
        }
        # Release at the last reported position. Complete this frame before
        # reusing a pointer ID, even when ten fingers are replaced at once.
        if self.active.keys() - pixels.keys():
            frame = []
            remaining = {}
            for contact, (pointer, last) in self.active.items():
                if contact in pixels:
                    frame.append((pointer, IN_RANGE | IN_CONTACT | UPDATE, pixels[contact]))
                    remaining[contact] = (pointer, pixels[contact])
                else:
                    frame.append((pointer, UP, last))
            self._inject(frame)
            self.active = remaining
            if self.active.keys() == pixels.keys():
                return

        used = {pointer for pointer, _ in self.active.values()}
        free = (i for i in range(1, MAX_CONTACTS + 1) if i not in used)
        frame = []
        current = {}
        for contact, location in pixels.items():
            if contact in self.active:
                pointer, _ = self.active[contact]
                flag = UPDATE
            else:
                pointer = next(free)
                flag = DOWN
            current[contact] = (pointer, location)
            frame.append((pointer, IN_RANGE | IN_CONTACT | flag, location))
        self._inject(frame)
        self.active = current
