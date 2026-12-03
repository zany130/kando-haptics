#!/bin/sh
set -eu
cd -- "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
printf '\nReady. Run: .venv/bin/python kando_haptics.py run\n'
