#!/bin/sh
cd "$(dirname "$0")" || exit 1
python3 -c 'import cryptography' || { echo 'Install dependency: python3 -m pip install -r requirements.txt'; exit 1; }
exec python3 app.py
