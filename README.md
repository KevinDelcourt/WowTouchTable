# TouchPlanet MTouch2 table driver

Turn a display with a TouchPlanet MTouch2 USB overlay into a touch table. The app reads the sensor grid, tracks up to ten fingertips and guides you through four-point calibration.

## Quick start

Extract the **whole folder** somewhere writable, such as Documents. Keep the files together. The first run needs internet access to install missing software. Later launches reuse the installed packages.

| Computer | First time | Every time after that |
| --- | --- | --- |
| Windows 10/11 x64 | Double-click **Start.cmd**, follow the prompts and check [WinUSB](#windows) once. | Double-click **Start.cmd**. |
| macOS | Install [Homebrew](https://brew.sh/) if needed, then double-click **Start.command**. Allow [Accessibility](#macos) when prompted. | Open **Start.command** for mouse control or **Start TUIO.command** for a compatible multitouch app. |
| Linux with GNOME on Wayland | Open a terminal in this folder and run `bash start.sh --setup`. | Search for **TouchPlanet** in Applications, or run `bash start.sh`. |

Connect the screen by HDMI and the overlay by **USB** before using the table. Set your display layout and rotation first. Close any other software using the controller. Leave the launcher terminal open during use.

The driver selects the Philips BDL5530QL automatically if it finds exactly one. Otherwise, use your mouse to pick the screen under the glass. Then [calibrate and start](#calibrate-and-start).

### Set up without the table

Open a terminal in the extracted folder. These commands install missing packages and exit before opening USB. The Linux command also adds the menu shortcut.

| Windows PowerShell | macOS or Linux Terminal |
| --- | --- |
| `.\Start.cmd --setup` | `bash start.sh --setup` |

Replace `--setup` with `--check` to check dependencies without installing anything, or `--list-displays` to see available screens. To skip the screen picker, use `--display 2` with the correct screen number. The numbers can change after reconnecting.

## Windows

The launcher offers to install [MSYS2](https://www.msys2.org/) through WinGet, then [updates MSYS2](https://www.msys2.org/docs/updating/) and installs its UCRT64 Python, GTK and USB packages. Close other MSYS2 sessions first. If a core update ends the session, reopen **Start.cmd** to finish. If WinGet is unavailable, install MSYS2 in `C:\msys64` yourself and reopen the launcher. For a custom installation, set `$env:MSYS2_ROOT = 'D:\msys64'` in PowerShell before running `.\Start.cmd`.

### One-time USB setup

If the controller already uses **WinUSB**, skip these steps. The launcher leaves USB drivers alone because other devices can share the same USB ID.

1. Run [Zadig](https://zadig.akeo.ie/) as administrator. Select **Options → List All Devices**.
2. Unplug and reconnect just the overlay. Verify that the entry that disappears and returns is **TouchPlanet MTouch2** with ID **0547:2001**. Stop if you cannot identify it. Never select a hub or an unrelated device.
3. Record the previous driver, select **WinUSB** and install it for that controller. This can disable vendor software. To undo the change, roll back the driver in Device Manager or reinstall the vendor package.
4. Reopen **Start.cmd** as your normal user. Keep the test window focused when you press Enter so [Windows touch injection](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-injecttouchinput) targets the correct monitor.

## macOS

The launcher installs Homebrew Python 3.14, GTK 4, [PyGObject](https://formulae.brew.sh/formula/pygobject3) and libusb. It creates a local `.venv` for PyUSB and selects it automatically. If Finder cannot run a `.command` file, open Terminal in this folder and run `bash start.sh` or `bash start.sh --tuio`.

- **Start.command** turns one finger into a mouse. Touch to press, move to drag and lift to release. Allow the requesting terminal or Python app under [System Settings → Privacy & Security → Accessibility](https://support.apple.com/guide/mac-help/allow-accessibility-apps-to-access-your-mac-mh43185/mac), then restart if needed.
- **Start TUIO.command** sends up to ten contacts to an app on this Mac and leaves the desktop mouse alone. Set the receiver to [TUIO 1.1](https://tuio.org/?specification=) `/tuio/2Dcur` on UDP `127.0.0.1:3333`. Messages include contact IDs, normalized positions and velocities, with motion acceleration set to zero.

## Linux

Use **GNOME on Wayland**. The launcher uses the system Python and can install missing packages through APT or DNF. Other distributions need Python 3.10+, PyGObject, GTK 4.12+ and `/usr/bin/pkexec`. The input mapping depends on GNOME's Mutter service.

Run as your normal user. Approve the authentication prompt when starting with the table attached. The helper opens the controller and `/dev/uinput`, drops administrator privileges and creates a temporary touchscreen. If `/dev/uinput` is missing, try `sudo modprobe uinput` and restart.

The menu shortcut points to this folder. Run `bash start.sh --setup` again if you move it. To remove the shortcut, delete `touchplanet.desktop` from `~/.local/share/applications` or the `applications` folder under `$XDG_DATA_HOME` if set.

## Calibrate and start

1. Keep hands off the glass during the brief idle measurement.
2. Tap **Use saved calibration** or press **Enter**. To align the table again, choose **Recalibrate** or press **R**. First use starts calibration automatically.
3. Hold one fingertip on each circle until it turns orange, then lift. The app saves `calibration.json` in this folder once all four points pass validation. Recalibrate after moving or rotating the overlay.
4. Try spread fingertips in the preview. Nearby fingers can merge. Press **R** if alignment is off.
5. Press **Enter** to test desktop input. Lift all fingers, then tap the confirmation circle with one finger. TUIO starts streaming after you lift.
6. Keep the small control window open. Choose **Stop table touch** or **Stop TUIO** to finish. **Esc** exits while the driver window has focus.

## Compatibility and troubleshooting

The target is a TouchPlanet MTouch2 with USB ID `0547:2001`, a 64 × 63 grid and bulk input on endpoint `0x88`. Ten simultaneous touches were confirmed on the original Ubuntu 26.04 GNOME Wayland table before the portability changes. Windows ten-contact injection and both macOS modes remain experimental pending hardware tests.

- **No table found** — Check the USB data cable separately from HDMI. On Linux run `lsusb -d 0547:2001`. On Windows check WinUSB. On macOS check System Information → USB and allow the accessory if prompted.
- **Missing modules** — Retry `--setup`, then `--check`. Use the platform launcher to select the matching [GTK bindings](https://pygobject.gnome.org/getting_started.html) and Python interpreter.
- **Wrong screen** — Restart after changing the layout. Try `--list-displays` and `--display N`. On Linux GNOME must map the virtual touchscreen to that same display. Mirroring can help diagnose a mismatch.
- **USB timeout or bad data** — Stop the driver, reconnect the overlay directly to a USB port and restart with hands off the glass.

For a raw USB check, stop the driver first and follow the probe's prompts. The original table sent packets continuously on `0x88`, even at idle. Endpoint `0x86` was silent. Packet counts alone cannot confirm touch detection.

| Platform | USB probe from the project folder |
| --- | --- |
| Linux | `sudo /usr/bin/python3 -I probe_touch.py` |
| Windows, MSYS2 UCRT64 shell | `python probe_touch.py` |
| macOS | `.venv/bin/python3 probe_touch.py` |

To check the output code without any hardware, run `python3 -m unittest -v` (`python -m unittest -v` in UCRT64). The tests simulate Windows touch, macOS mouse events and TUIO bundles.
