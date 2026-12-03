#!/bin/sh
set -eu
cd -- "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
case "${1-}" in
    ""|--desktop) ;;
    *) printf 'Usage: ./setup.sh [--desktop]\n' >&2; exit 2 ;;
esac
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
if [ "${1-}" = --desktop ]; then
    SKIP_CYTHON=1 .venv/bin/python -m pip install --no-binary dbus-fast -r requirements-desktop.txt
fi
printf '\nReady. Run: .venv/bin/python kando_haptics.py run\n'
