#!/bin/sh
set -eu
cd "$(dirname "$0")"

if [ -x .ocr-venv/bin/python ]; then
    exec .ocr-venv/bin/python -X utf8 launch.py "$@"
elif command -v python3.12 >/dev/null 2>&1; then
    exec python3.12 -X utf8 launch.py "$@"
elif command -v python3 >/dev/null 2>&1; then
    exec python3 -X utf8 launch.py "$@"
fi
echo 'Для запуска нужен Python 3.12: https://www.python.org/downloads/' >&2
exit 1
