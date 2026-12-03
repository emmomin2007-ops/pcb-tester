#!/bin/sh
# Instala o pcbsim num venv em ~/.venvs/pcb-tester (macOS).
# Fora do projeto porque em ~/Documents o macOS pode esconder os .pth.
set -e
cd "$(dirname "$0")/.."
brew install libgcrypt glib pixman sdl2 libslirp ninja pkg-config
V="$HOME/.venvs/pcb-tester"
python3 -m venv "$V"
"$V"/bin/pip install -q -e '.[firmware,dev]'
chflags nohidden "$V"/lib/python3*/site-packages/*.pth 2>/dev/null || true
"$V"/bin/pcbsim instalar-qemu
"$V"/bin/pcbsim instalar-qemu --compilar
"$V"/bin/pcbsim verificar
echo "Pronto. Para usar: source $V/bin/activate && pcbsim simular examples/reles-4-canais"
