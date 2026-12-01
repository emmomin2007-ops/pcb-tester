#!/bin/sh
# Instala o pcbsim num venv em .venv (macOS).
set -e
cd "$(dirname "$0")/.."
brew install libgcrypt glib pixman sdl2 libslirp
python3 -m venv .venv
.venv/bin/pip install -q -e '.[firmware,dev]'
# O macOS pode marcar os .pth como ocultos (ex.: pasta no iCloud) e o
# Python 3.13+ ignora-os, o que dá "No module named 'pcbsim'".
chflags nohidden .venv/lib/python3*/site-packages/*.pth 2>/dev/null || true
.venv/bin/pcbsim instalar-qemu
.venv/bin/pcbsim verificar
echo "Pronto. Para usar: source .venv/bin/activate && pcbsim simular examples/blink"
