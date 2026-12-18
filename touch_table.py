"""Launch the TouchPlanet MTouch2 table on Linux, Windows or macOS."""

import argparse
import json
import os
import sys
import threading
from math import dist
from pathlib import Path
from statistics import median


def options():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="check dependencies without the table")
    parser.add_argument("--list-displays", action="store_true", help="list screens without opening USB")
    parser.add_argument("--display", type=int, metavar="N", help="screen number from --list-displays")
    parser.add_argument("--tuio", action="store_true", help="macOS only: send TUIO to localhost port 3333")
    args = parser.parse_args()
    if args.tuio and sys.platform != "darwin":
        parser.error("--tuio is for macOS")
    if args.display is not None and args.display < 1:
        parser.error("display numbers start at 1")
    return args


if __name__ == "__main__":
    args = options()
    if sys.platform == "win32":
        os.environ.setdefault("GDK_WIN32_PER_MONITOR_HIDPI", "1")
    if sys.version_info < (3, 10):  # noqa: UP036 - explain unsupported system Pythons before importing mtouch
        raise SystemExit("TouchPlanet requires Python 3.10 or newer.")
    if sys.platform == "linux" and not (args.check or args.list_displays):
        if not os.getuid() or not os.environ.get("WAYLAND_DISPLAY"):
            raise SystemExit("Run as your normal user in the Ubuntu Wayland desktop.")
        # Avoid an administrator prompt if the USB cable is disconnected.
        from probe_touch import controller
        controller()
        helper = Path(__file__).resolve().with_name("probe_touch.py")
        os.execl("/usr/bin/pkexec", "pkexec", "--disable-internal-agent", "/usr/bin/python3",
                 "-I", "-B", "-u", str(helper), "--table", str(args.display or 0),
                 os.environ["WAYLAND_DISPLAY"])

try:
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Gdk", "4.0")
    from gi.repository import Gdk, GLib, Gtk
except (ImportError, ValueError) as error:
    raise SystemExit(f"GTK 4 could not load ({error}). Run the TouchPlanet launcher to install it.") from error

from mtouch import MAX_CONTACTS, TARGETS, Calibration, Sensor, scans

CONFIG = Path(__file__).with_name("calibration.json")
MODEL = "BDL5530QL"


class TouchCounter(Gtk.Gesture):
    """Count active GTK touch sequences without claiming them from the tap gesture."""

    def count(self):
        return sum(sequence is not None for sequence in self.get_sequences())


class Table:
    def __init__(self, monitor, device, loop, tuio=False):
        self.monitor = monitor
        self.loop = loop
        self.device = device
        self.tuio = tuio
        self.mouse = sys.platform == "darwin" and not tuio
        self.was_touching = False
        self.test_started = False
        self.enabled = False
        self.confirmed = False
        self.calibration = None
        self.corners = []
        self.samples = []
        self.wait_release = False
        self.menu_press = None
        self.sensor_peak = 0
        self.native_count = 0
        self.native_peak = 0
        self.multiple = False
        self.window = Gtk.Window(title="TouchPlanet • Touch test")
        self.window.connect("close-request", lambda *_: loop.quit())
        monitor.connect("invalidate", lambda *_: loop.quit())
        monitor.connect("notify::geometry", lambda *_: loop.quit())
        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self.key)
        self.window.add_controller(keys)
        self.touches = TouchCounter(n_points=MAX_CONTACTS)
        self.touches.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        self.window.add_controller(self.touches)
        tap = Gtk.GestureClick(touch_only=sys.platform == "linux")
        tap.connect("released", self.confirm)
        self.window.add_controller(tap)
        style = Gtk.CssProvider()
        style.load_from_string("""
            window {background: #101c2b; color: #f1f6fc;}
            .title {font: bold 34px sans-serif;}
            .hint {font: 22px sans-serif; color: #b2c7da;}
            .choices button {font: bold 25px sans-serif; min-height: 92px; padding: 0 34px;}
            .choices .saved {background: #39dfbe; color: #101c2b;}
            .choices button:focus-visible {outline: 3px solid white; outline-offset: 4px;}
            .target {background: #39dfbe; border: 5px solid white; border-radius: 50%;}
            .held {background: #ffb650;}
        """)
        Gtk.StyleContext.add_provider_for_display(monitor.get_display(), style, 600)
        overlay = Gtk.Overlay()
        self.window.set_child(overlay)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18,
                      valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER)
        self.title = Gtk.Label(css_classes=["title"])
        self.hint = Gtk.Label(css_classes=["hint"], justify=Gtk.Justification.CENTER)
        self.menu = Gtk.Box(spacing=24, homogeneous=True, visible=False, css_classes=["choices"])
        self.saved = Gtk.Button(label="Use saved calibration", css_classes=["saved"])
        self.recalibrate = Gtk.Button(label="Recalibrate")
        self.saved.connect("clicked", lambda *_: self.preview())
        self.recalibrate.connect("clicked", lambda *_: self.start_calibration())
        self.menu.append(self.saved)
        self.menu.append(self.recalibrate)
        box.append(self.title)
        box.append(self.menu)
        box.append(self.hint)
        overlay.set_child(box)
        self.canvas = Gtk.Fixed(can_target=False)
        overlay.add_overlay(self.canvas)
        self.dots = []
        for _ in range(MAX_CONTACTS):
            dot = Gtk.Box(css_classes=["target"], visible=False)
            dot.set_size_request(60, 60)
            self.canvas.put(dot, 0, 0)
            self.dots.append(dot)
        self.title.set_text("Keep hands off the table")
        self.hint.set_text("Measuring the idle signal…")
        self.window.fullscreen_on_monitor(monitor)
        self.window.present()

    def show_dots(self, points):
        for i, dot in enumerate(self.dots):
            dot.set_visible(i < len(points))
            if i < len(points):
                x, y = points[i]
                self.canvas.move(dot, x * self.window.get_width() - 30,
                                 y * self.window.get_height() - 30)

    def start_calibration(self):
        self.menu.set_visible(False)
        self.menu_press = None
        self.corners.clear()
        self.samples.clear()
        self.calibration = None
        self.wait_release = True
        self.target()

    def target(self):
        self.title.set_text(f"Hold one finger on the circle  ·  {len(self.corners)+1} of 4")
        self.hint.set_text("Lift when it turns orange.     Esc to exit")
        self.dots[0].remove_css_class("held")
        self.show_dots([TARGETS[len(self.corners)]])

    def preview(self):
        self.menu.set_visible(False)
        self.menu_press = None
        self.title.set_text("Try up to ten fingers")
        action = "test desktop touch"
        if self.mouse:
            action = "test one-finger mouse control"
        elif self.tuio:
            action = "start TUIO on localhost port 3333"
        self.hint.set_text(f"Enter to {action}     •     R to recalibrate     •     Esc to exit")
        self.show_dots([])

    def ready(self):
        try:
            self.calibration = Calibration(json.loads(CONFIG.read_text()))
        except (OSError, ValueError) as error:
            print("Recalibrating:", error)
            self.start_calibration()
            return
        self.title.set_text("Table calibration")
        self.hint.set_text("Enter to use saved calibration     •     R to recalibrate     •     Esc to exit")
        self.menu.set_visible(True)
        self.saved.grab_focus()

    def menu_touch(self, points):
        # Desktop events stay disabled until the input test. Hit-test the
        # actual GTK buttons locally using the saved sensor mapping.
        if not points:
            button = self.menu_press
            self.menu_press = None
            if button:
                button.emit("clicked")
            return
        if len(points) == 1:
            x, y = self.calibration.map(next(iter(points.values())))
            x *= self.window.get_width()
            y *= self.window.get_height()
            for button in (self.saved, self.recalibrate):
                ok, bounds = button.compute_bounds(self.window)
                if (ok and bounds.get_x() <= x < bounds.get_x() + bounds.get_width()
                        and bounds.get_y() <= y < bounds.get_y() + bounds.get_height()
                        and self.menu_press in (None, button)):
                    self.menu_press = button
                    return
        self.menu_press = None
        self.wait_release = True

    def key(self, controller, key, code, state):
        if key == Gdk.KEY_Escape:
            self.loop.quit()
        elif key in (Gdk.KEY_r, Gdk.KEY_R) and not self.enabled:
            self.start_calibration()
        elif key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) and self.calibration and not self.enabled:
            if self.menu.get_visible():
                button = self.recalibrate if self.recalibrate.has_focus() else self.saved
                button.emit("clicked")
                return True
            if self.tuio:
                self.wait_release = True
                self.enabled = True
                self.start_desktop()
                return True
            actual = self.window.get_display().get_monitor_at_surface(self.window.get_surface())
            if actual != self.monitor:
                self.hint.set_text("The test window is on another display. Check the screen selection.")
                return True
            try:
                self.device.activate(self.monitor)
            except (OSError, RuntimeError) as error:
                print("Cannot start desktop input:", error)
                self.hint.set_text(str(error))
                return True
            self.enabled = True
            self.wait_release = True
            self.title.set_text("Test one-finger mouse control" if self.mouse
                                else "Spread up to ten fingers on the glass")
            self.hint.set_text("Lift all fingers, then tap the circle with one finger to start desktop touch.     Esc to exit")
            self.show_dots([(0.5, 0.7)])
            print("Waiting for a tap on the circle")
        else:
            return False
        return True

    def observe_touch(self):
        count = self.touches.count()
        if count == self.native_count:
            return
        self.native_count = count
        if count > self.native_peak:
            self.native_peak = count
            print("Simultaneous desktop touches:", count)
        if count == 0:
            print("All desktop touches released")
        self.title.set_text(f"Desktop touches   {count}     •     Peak   {self.native_peak}")

    def confirm(self, gesture, count, x, y):
        if not self.test_started or self.confirmed or self.multiple:
            return
        target = self.window.get_width() * 0.5, self.window.get_height() * 0.7
        if dist((x, y), target) > 90:
            return
        print("Tap received. Distance from target (pixels):", round(dist((x, y), target)))
        self.start_desktop()

    def start_desktop(self):
        self.confirmed = True
        self.window.unfullscreen()
        self.window.set_default_size(380, 120)
        self.window.set_child(None)
        stop = Gtk.Button(label="Stop TUIO" if self.tuio else "Stop table touch")
        stop.connect("clicked", lambda *_: self.loop.quit())
        self.window.set_child(stop)
        print("TUIO enabled" if self.tuio else "Desktop input enabled")

    def update(self, points):
        if self.wait_release:
            if not points:
                self.wait_release = False
                print("Ready for touch")
                if not self.calibration:
                    self.target()
            return
        if self.menu.get_visible():
            self.menu_touch(points)
            return
        if self.calibration:
            positions = {}
            for contact, point in points.items():
                x, y = self.calibration.map(point)
                positions[contact] = (min(1, max(0, x)), min(1, max(0, y)))
            if len(points) > self.sensor_peak:
                self.sensor_peak = len(points)
                print("Simultaneous sensor contacts:", self.sensor_peak)
            if self.enabled:
                if not self.confirmed:
                    if not self.mouse:
                        self.observe_touch()
                    if points and not self.was_touching:
                        self.test_started = True
                        self.multiple = False
                    if len(points) > 1:
                        self.multiple = True
                    self.was_touching = bool(points)
                self.device.send(positions)
            else:
                self.show_dots(list(positions.values()))
                self.title.set_text(f"Touches   {len(points)} / {MAX_CONTACTS}" if points
                                    else "Try up to ten fingers")
            return
        if len(points) != 1:
            self.samples.clear()
            return
        point = next(iter(points.values()))
        if self.samples and dist(point, self.samples[0]) > 1.2:
            self.samples.clear()
        self.samples.append(point)
        if len(self.samples) < 14:
            return
        self.corners.append(tuple(map(median, zip(*self.samples))))
        print("Target", len(self.corners), self.corners[-1])
        self.samples.clear()
        self.dots[0].add_css_class("held")
        self.title.set_text("Lift your finger")
        self.wait_release = True
        if len(self.corners) == 4:
            try:
                self.calibration = Calibration(self.corners)
            except ValueError as error:
                print(error)
                self.corners.clear()
                self.title.set_text(str(error))
                return
            temp = CONFIG.with_suffix(".tmp")
            temp.write_text(json.dumps(self.corners) + "\n")
            temp.replace(CONFIG)
            self.dots[0].remove_css_class("held")
            self.preview()
            print("Alignment preview ready")


def display_label(number, monitor):
    rect = monitor.get_geometry()
    return (f"{number}  {monitor.get_model() or 'Unknown display'}  "
            f"{monitor.get_connector() or ''}  {rect.width} × {rect.height}")


def choose_display(monitors):
    """Offer a click-through fallback when the display has a different EDID name."""
    selected = None
    loop = GLib.MainLoop()
    window = Gtk.Window(title="TouchPlanet • Choose the table display")
    window.connect("close-request", lambda *_: loop.quit())
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                  margin_top=24, margin_bottom=24, margin_start=24, margin_end=24)
    box.append(Gtk.Label(label="Which screen is under the touch overlay?"))

    def choose(button, monitor):
        nonlocal selected
        selected = monitor
        loop.quit()

    for number, monitor in enumerate(monitors, 1):
        button = Gtk.Button(label=display_label(number, monitor), height_request=52)
        button.connect("clicked", choose, monitor)
        box.append(button)
    window.set_child(box)
    window.present()
    loop.run()
    window.destroy()
    if selected is None:
        raise SystemExit(0)
    if not selected.is_valid():
        raise SystemExit("Display disconnected. Reconnect the table and restart.")
    return selected


def select_display(number=None, list_only=False):
    Gtk.init()
    display = Gdk.Display.get_default()
    if display is None:
        raise SystemExit("No graphical desktop available.")
    monitors = list(display.get_monitors())
    if not monitors:
        raise SystemExit("No displays detected.")
    if list_only:
        for i, monitor in enumerate(monitors, 1):
            print(display_label(i, monitor))
        return
    if number is not None:
        if 1 <= number <= len(monitors):
            return monitors[number - 1]
        raise SystemExit("Unknown display. Check --list-displays.")
    matches = [m for m in monitors if MODEL in (m.get_model() or "").upper()]
    return matches[0] if len(matches) == 1 else choose_display(monitors)


def run(packets, monitor, device, tuio=False):
    loop = GLib.MainLoop()
    table = Table(monitor, device, loop, tuio)
    stopping = threading.Event()
    errors = []

    def update(points):
        try:
            table.update(points)
        except (OSError, RuntimeError) as error:
            errors.append(error)
            loop.quit()

    def read_sensor():
        sensor = Sensor()
        try:
            for frame in scans(packets):
                if stopping.is_set():
                    break
                warming = sensor.warmup
                points = sensor.update(frame)
                if warming == 1:
                    GLib.idle_add(table.ready)
                elif not warming:
                    GLib.idle_add(update, points)
        except (OSError, RuntimeError, ValueError) as error:
            errors.append(error)
        finally:
            GLib.idle_add(loop.quit)

    worker = threading.Thread(target=read_sensor)
    worker.start()
    try:
        loop.run()
    finally:
        stopping.set()
        try:
            if table.enabled:
                device.send({})
        finally:
            table.window.destroy()
            worker.join()
    if errors:
        raise SystemExit(f"Table stopped: {errors[0]}") from errors[0]


def portable_main(args):
    from probe_touch import usb_controller, usb_packets

    with usb_controller() as controller:
        monitor = select_display(args.display)
        if sys.platform == "win32":
            from windows_touch import WindowsTouch
            device = WindowsTouch()
        elif sys.platform == "darwin":
            from mac_touch import MacMouse, Tuio
            device = Tuio() if args.tuio else MacMouse()
        else:
            raise SystemExit("Supported platforms are Linux, Windows and macOS.")
        try:
            run(usb_packets(controller), monitor, device, args.tuio)
        finally:
            if args.tuio:
                device.socket.close()


if __name__ == "__main__":
    if args.check:
        if Gtk.check_version(4, 12, 0):
            raise SystemExit("TouchPlanet requires GTK 4.12 or newer.")
        if sys.platform == "linux":
            if not os.access("/usr/bin/pkexec", os.X_OK):
                raise SystemExit("Install pkexec to enable touchscreen access.")
        else:
            from probe_touch import usb_backend
            usb_backend()
        print("TouchPlanet dependencies are ready.")
    elif args.list_displays:
        select_display(list_only=True)
    else:
        try:
            portable_main(args)
        except OSError as error:
            raise SystemExit(f"Table access failed: {error}. Check USB setup and permissions in README.md.") from error
