#!/bin/sh
# Pakai python venv Hermes (punya Pillow) untuk mode potong.
PY=$(ls -t ~/.hermes/installs/*/environments/*/venv/bin/python 2>/dev/null | head -1)
exec "${PY:-python3}" "$(dirname "$0")/transkrip.py" "$@"
