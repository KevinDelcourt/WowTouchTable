"""Hardware-free checks for the platform event formats and contact lifetimes."""

import ctypes as ct
import struct
import unittest
from unittest.mock import Mock, patch

import mac_touch as mac
import windows_touch as win


class WindowsTests(unittest.TestCase):
    def test_windows_x64_layout(self):
        if ct.sizeof(ct.c_void_p) == 8:
            self.assertEqual(ct.sizeof(win.PointerInfo), 96)
            self.assertEqual(ct.sizeof(win.TouchInfo), 144)
            self.assertEqual(win.PointerInfo.ptPixelLocation.offset, 32)

    def test_replace_ten_contacts_and_release_at_last_position(self):
        with patch.object(win, "user32") as api:
            screen = win.WindowsTouch()
        screen.bounds = win.Rect(-1920, 100, 0, 1180)
        inject = api.return_value.InjectTouchInput
        screen.send({i: (0, 0) for i in range(10)})
        screen.send({i: (1, 1) for i in reversed(range(10))})
        screen.send({i: (0.5, 0.5) for i in range(10, 20)})
        screen.send({})
        self.assertEqual(inject.call_count, 5)
        for call, action in zip(inject.call_args_list, [win.DOWN, win.UPDATE, win.UP, win.DOWN, win.UP]):
            count, frame = call.args
            self.assertEqual(count, 10)
            self.assertEqual({item.pointerInfo.pointerId for item in frame}, set(range(1, 11)))
            for item in frame:
                info = item.pointerInfo
                self.assertEqual(info.pointerType, win.PT_TOUCH)
                expected = action if action == win.UP else action | win.IN_RANGE | win.IN_CONTACT
                self.assertEqual(info.pointerFlags, expected)
        up = inject.call_args_list[2].args[1][0].pointerInfo.ptPixelLocation
        self.assertEqual((up.x, up.y), (-1, 1179))
        self.assertEqual(screen.active, {})

    def test_survivor_keeps_its_pointer(self):
        with patch.object(win, "user32") as api:
            screen = win.WindowsTouch()
        screen.bounds = win.Rect(0, 0, 100, 100)
        screen.send({3: (0, 0), 42: (0.4, 0.2)})
        screen.send({42: (0.5, 0.1)})
        _, frame = api.return_value.InjectTouchInput.call_args.args
        self.assertEqual(frame[0].pointerInfo.pointerFlags, win.UP)
        self.assertEqual(frame[1].pointerInfo.pointerId, 2)
        self.assertEqual(frame[1].pointerInfo.pointerFlags, win.UPDATE | win.IN_RANGE | win.IN_CONTACT)


class MacTests(unittest.TestCase):
    def test_primary_lift_does_not_transfer_drag(self):
        with patch.object(mac, "core_graphics"), patch.object(mac.ct, "CDLL"):
            mouse = mac.MacMouse()
        mouse.bounds = mac.Rect(mac.Point(-800, 0), 800, 600)
        mouse.send({0: (0, 0)})
        mouse.send({0: (1, 1), 1: (0.5, 0.5)})
        mouse.send({1: (0.5, 0.5)})
        mouse.send({1: (0.6, 0.5)})
        mouse.send({})
        mouse.send({2: (0.1, 0.1)})
        mouse.send({})
        events = mouse.cg.CGEventCreateMouseEvent.call_args_list
        self.assertEqual([call.args[1] for call in events], [1, 6, 2, 1, 2])
        up = events[2].args[2]
        self.assertEqual((up.x, up.y), (-1, 599))
        self.assertEqual(mouse.release.call_count, 5)

    def test_tuio_bundle_and_release(self):
        with patch.object(mac.socket, "socket", return_value=Mock()):
            sender = mac.Tuio()
        sender.send({i: (i / 10, 0.25) for i in range(10)})
        sender.send({})
        for index, call in enumerate(sender.socket.sendto.call_args_list):
            data, target = call.args
            self.assertEqual(target, ("127.0.0.1", 3333))
            self.assertEqual(data[:16], b"#bundle" + bytes(8) + b"\x01")
            messages = []
            offset = 16
            while offset < len(data):
                length, = struct.unpack_from(">I", data, offset)
                offset += 4
                self.assertEqual(length % 4, 0)
                messages.append(data[offset:offset + length])
                offset += length
            self.assertEqual(len(messages), 12 if index == 0 else 2)
            self.assertIn(b"alive\0", messages[0])
            self.assertIn(b"fseq\0", messages[-1])
            self.assertEqual(struct.unpack(">i", messages[-1][-4:])[0], index)
        self.assertEqual(sender.socket.sendto.call_count, 2)


if __name__ == "__main__":
    unittest.main()
