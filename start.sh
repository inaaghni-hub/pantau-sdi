#!/bin/sh
# Jalankan Pantau SDI dari folder ini (dipakai juga oleh layanan systemd).
cd "$(dirname "$0")" || exit 1
exec python3 app.py
