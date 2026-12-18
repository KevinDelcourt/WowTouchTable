"""Read the TouchPlanet MTouch2 via Linux usbfs or PyUSB on macOS and Windows."""

import ctypes
import errno
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from pathlib import Path

if sys.platform == "linux":
    import fcntl
    import pwd


def usb_backend():
    """Find libusb without requiring a connected table."""
    try:
        import usb.backend.libusb1
    except ImportError as error:
        raise SystemExit("Install PyUSB and libusb as described in README.md.") from error

    backend = usb.backend.libusb1.get_backend()
    if backend is None and sys.platform == "darwin":
        # Homebrew libraries on Apple Silicon may be outside the default search path.
        for prefix in ("/opt/homebrew", "/usr/local"):
            library = Path(prefix) / "lib/libusb-1.0.dylib"
            if library.exists():
                backend = usb.backend.libusb1.get_backend(find_library=lambda name, path=library: str(path))
                if backend is not None:
                    break
    if backend is None:
        raise SystemExit("libusb 1.0 could not be loaded. Check the platform setup in README.md.")
    return backend


@contextmanager
def usb_controller():
    """Open only the matching MTouch2 interface, without resetting its configuration."""
    backend = usb_backend()
    import usb.core
    import usb.util

    for device in usb.core.find(find_all=True, idVendor=0x0547, idProduct=0x2001, backend=backend):
        try:
            if device.manufacturer != "TouchPlanet" or device.product != "MTouch2":
                continue
            interface = device.get_active_configuration()[0, 0]
            endpoint = usb.util.find_descriptor(interface, bEndpointAddress=0x88)
            if (interface.bInterfaceClass != 0xff or endpoint is None
                    or usb.util.endpoint_type(endpoint.bmAttributes) != usb.util.ENDPOINT_TYPE_BULK):
                raise SystemExit("Unexpected MTouch2 USB interface. Expected bulk IN endpoint 0x88.")
            usb.util.claim_interface(device, 0)
            yield device
            return
        finally:
            usb.util.dispose_resources(device)
    raise SystemExit("TouchPlanet MTouch2 not detected. Check USB and the driver setup in README.md.")


def usb_packets(device, endpoint=0x88, deadline=None):
    import usb.core

    interface = device.get_active_configuration()[0, 0]
    size = next(ep.wMaxPacketSize for ep in interface if ep.bEndpointAddress == endpoint)
    while deadline is None or time.monotonic() < deadline:
        try:
            data = bytes(device.read(endpoint, size, timeout=500))
        except usb.core.USBTimeoutError:
            if deadline is None:
                raise
            continue
        for offset in range(0, len(data), 64):
            yield data[offset:offset + 64]


class BulkRead(ctypes.Structure):
    _fields_ = [
        ("endpoint", ctypes.c_uint),
        ("length", ctypes.c_uint),
        ("timeout_ms", ctypes.c_uint),
        ("data", ctypes.c_void_p),
    ]


# USBDEVFS_BULK from linux/usbdevice_fs.h, _IOWR('U', 2, struct usbdevfs_bulktransfer)
USBDEVFS_BULK = 0xC0005502 | (ctypes.sizeof(BulkRead) << 16)
USBDEVFS_CLAIMINTERFACE = 0x8004550F


def controller():
    for device in Path("/sys/bus/usb/devices").glob("[0-9]*"):
        if not (device / "manufacturer").exists() or not (device / "product").exists():
            continue
        identity = [(device / key).read_text().strip()
                    for key in ("idVendor", "idProduct", "manufacturer", "product")]
        if identity != ["0547", "2001", "TouchPlanet", "MTouch2"]:
            continue
        interface = device / (device.name + ":1.0")
        if (interface / "driver").exists():
            raise SystemExit("A driver is now attached. Skipping raw reads.")
        bus = int((device / "busnum").read_text())
        number = int((device / "devnum").read_text())
        return Path(f"/dev/bus/usb/{bus:03}/{number:03}")
    raise SystemExit("TouchPlanet MTouch2 not detected. Connect the overlay's USB cable and restart.")


def packets(handle, endpoint, deadline=None):
    buffer = ctypes.create_string_buffer(64)
    request = BulkRead(endpoint, len(buffer), 250, ctypes.addressof(buffer))
    while deadline is None or time.monotonic() < deadline:
        try:
            size = fcntl.ioctl(handle, USBDEVFS_BULK, request)
        except OSError as error:
            if deadline is not None and error.errno == errno.ETIMEDOUT:
                continue
            raise
        if size:
            yield buffer.raw[:size]


def read_endpoint(handle, endpoint, deadline):
    count = 0
    examples = []
    reader = packets if sys.platform == "linux" else usb_packets
    for packet in reader(handle, endpoint, deadline):
        count += 1
        if len(examples) < 5 and packet not in examples:
            examples.append(packet)
        if "--stream" in sys.argv:
            print(f"{time.monotonic():.6f} {endpoint:02x} {packet.hex()}")
    return count, examples


def sample(handle, seconds):
    deadline = time.monotonic() + seconds
    with ThreadPoolExecutor(max_workers=2) as pool:
        reads = {ep: pool.submit(read_endpoint, handle, ep, deadline) for ep in (0x86, 0x88)}
    for endpoint, result in reads.items():
        count, examples = result.result()
        print(f"Endpoint {endpoint:#x}: {count} packets")
        for packet in examples:
            print(" ", packet.hex(" "))


def probe(handle):
    input("Keep hands off the table and press Enter for a 4-second baseline. ")
    sample(handle, 4)
    input("Press Enter, then tap and drag on the table for 10 seconds. ")
    sample(handle, 10)
    print("Done. You can stop touching the table.")


def main():
    if sys.platform != "linux":
        with usb_controller() as device:
            return probe(device)
    path = controller()
    print("TouchPlanet MTouch2 detected at", path)
    # Linux requires a writable file descriptor even for IN transfers.
    with ExitStack() as stack:
        handle = stack.enter_context(path.open("r+b", buffering=0))
        table = "--table" in sys.argv
        if table:
            output = stack.enter_context(open("/dev/uinput", "r+b", buffering=0))
        if os.geteuid() == 0 and "PKEXEC_UID" in os.environ:
            user = pwd.getpwuid(int(os.environ["PKEXEC_UID"]))
            os.setgroups([])
            os.setgid(user.pw_gid)
            os.setuid(user.pw_uid)
            os.environ.update(HOME=user.pw_dir, USER=user.pw_name, LOGNAME=user.pw_name)
            os.chdir(user.pw_dir)
        fcntl.ioctl(handle, USBDEVFS_CLAIMINTERFACE, ctypes.c_uint(0))
        if table:
            if os.geteuid() == 0:
                raise SystemExit("Launch touch_table.py as your desktop user.")
            runtime = f"/run/user/{os.getuid()}"
            os.environ.update(XDG_RUNTIME_DIR=runtime, WAYLAND_DISPLAY=sys.argv[-1],
                              DBUS_SESSION_BUS_ADDRESS=f"unix:path={runtime}/bus")
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            from linux_touch import Touchscreen
            from touch_table import run, select_display

            number = int(sys.argv[-2]) if sys.argv[-2] != "--table" else 0
            monitor = select_display(number or None)
            return run(packets(handle, 0x88), monitor, Touchscreen(output, monitor))
        probe(handle)


if __name__ == "__main__":
    try:
        main()
    except OSError as error:
        raise SystemExit(f"USB access failed: {error}") from error
