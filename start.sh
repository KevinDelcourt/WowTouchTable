#!/usr/bin/env bash
# Launch from a terminal, the Linux applications menu, or Start.command.
set -eu
cd -- "$(dirname "$0")"
unset PYTHONHOME PYTHONPATH
export PYTHONNOUSERSITE=1

if [[ ${1:-} == --desktop ]]; then
    shift
    # Keep errors visible when a double-click opens a temporary terminal.
    wait_on_error() {
        status=$?
        if [[ $status != 0 && -t 0 ]]; then
            read -r -p "Press Return to close. " _ || true
        fi
        exit "$status"
    }
    trap wait_on_error EXIT
fi

if [[ ! -f touch_table.py ]]; then
    echo "Extract the entire TouchPlanet folder before running the launcher." >&2
    exit 1
fi

linux_packages() {
    echo "Installing the Python, GTK and authentication packages for TouchPlanet..."
    if command -v apt-get >/dev/null; then
        sudo apt-get update
        sudo apt-get install python3 python3-gi gir1.2-gtk-4.0 pkexec
    elif command -v dnf >/dev/null; then
        sudo dnf install python3 python3-gobject gtk4 /usr/bin/pkexec
    else
        echo "Install Python 3.10+, PyGObject, GTK 4.12+ and pkexec, then retry." >&2
        exit 1
    fi
}

mac_packages() {
    # Finder may not load the user's Homebrew PATH.
    export PATH="$PATH:/opt/homebrew/bin:/usr/local/bin"
    if ! command -v brew >/dev/null; then
        echo "Install Homebrew from https://brew.sh/ and open Start.command again." >&2
        exit 1
    fi
    echo "Installing TouchPlanet dependencies with Homebrew..."
    brew install python@3.14 gtk4 pygobject3 libusb
    local prefix
    prefix=$(brew --prefix python@3.14)
    "$prefix/bin/python3.14" -m venv --system-site-packages .venv
    "$python" -m pip install pyusb
}

install_shortcut() {
    local apps="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
    # Path is a desktop-entry string. Keep special characters out of Exec.
    local folder=${PWD//\\/\\\\}
    folder=${folder//$'\n'/\\n}
    mkdir -p "$apps"
    cat > "$apps/touchplanet.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=TouchPlanet
Comment=Calibrate and run the MTouch2 table
Path=$folder
Exec=/usr/bin/bash ./start.sh --desktop
Icon=input-touchscreen
Terminal=true
Categories=Utility;
EOF
    echo "Open TouchPlanet from your applications menu to start."
}

platform=$(uname -s)
case "$platform" in
    Linux) python=/usr/bin/python3 ;;
    Darwin) python=.venv/bin/python3 ;;
    *) echo "On Windows, open Start.cmd. This script supports Linux and macOS." >&2; exit 1 ;;
esac

if [[ ${1:-} == --check ]]; then
    if [[ ! -x $python ]]; then
        echo "Run bash start.sh --setup first." >&2
        exit 1
    fi
    "$python" touch_table.py --check
    exit 0
fi

if [[ ! -x $python ]] || ! "$python" touch_table.py --check >/dev/null 2>&1; then
    if [[ $platform == Linux ]]; then
        linux_packages
    else
        mac_packages
    fi
    "$python" touch_table.py --check
fi

if [[ ${1:-} == --setup ]]; then
    if [[ $platform == Linux ]]; then
        install_shortcut
    fi
    echo "TouchPlanet setup complete. You can connect the table now."
    exit 0
fi

"$python" touch_table.py "$@"
