#!/bin/sh
cd -- "$(dirname -- "$0")" || exit 1
exec python3 -I -B kit/app/__main__.py
