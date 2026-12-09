import os
import subprocess
import sys
import time

import pytest

from pcbsim import firmware, qemu
from pcbsim.board import Periferico
from pcbsim.sim import OutputModel as LedModel


def test_merge_flash(tmp_path):
    a = tmp_path / "boot.bin"
    a.write_bytes(b"\x01\x02")
    b = tmp_path / "app.bin"
    b.write_bytes(b"\xaa" * 4)
    out = firmware.merge_flash([(0x10000, b), (0x1000, a)], tmp_path / "f.bin", size=0x20000)
    data = out.read_bytes()
    assert len(data) == 0x20000
    assert data[0x1000:0x1002] == b"\x01\x02"
    assert data[0x10000:0x10004] == b"\xaa" * 4
    assert data[0] == 0xFF


def test_metadata_platformio(tmp_path):
    for n in ("bootloader.bin", "partitions.bin", "boot_app0.bin", "firmware.bin", "firmware.elf"):
        (tmp_path / n).write_bytes(b"x")
    meta = {
        "esp32dev": {
            "prog_path": str(tmp_path / "firmware.elf"),
            "extra": {
                "flash_images": [
                    {"offset": "0x1000", "path": str(tmp_path / "bootloader.bin")},
                    {"offset": "0x8000", "path": str(tmp_path / "partitions.bin")},
                    {"offset": "0xe000", "path": str(tmp_path / "boot_app0.bin")},
                ],
                "application_offset": "0x10000",
            },
        }
    }
    b = firmware._build_from_metadata(meta, "esp32dev")
    assert [o for o, _ in b.images] == [0x1000, 0x8000, 0xE000, 0x10000]
    assert b.images[-1][1].name == "firmware.bin"


def test_tracker_e_led():
    led = LedModel(Periferico("led", "D1", 2, "alto", "N"))
    changes = []

    def on(state, g, lvl):
        changes.append((g, lvl))
        led.update(state)

    t = qemu.GpioTracker(on_change=on)
    line = "memory_region_ops_write cpu 0 mr 0x1 addr 0x3ff4{off:03x} value 0x{v:x} size 4 name 'esp32.gpio'"
    t.feed_line(line.format(off=0x024, v=1 << 2))  # pinMode(2, OUTPUT)
    assert not led.ativo
    t.feed_line(line.format(off=0x008, v=1 << 2))  # digitalWrite(2, HIGH)
    assert led.ativo
    t.feed_line(line.format(off=0x00C, v=1 << 2))  # digitalWrite(2, LOW)
    assert not led.ativo and led.transicoes == 2
    # escritas noutros blocos são ignoradas
    assert not t.feed_line("memory_region_ops_write cpu 0 mr 0x1 addr 0x3ff40000 value 0x41 size 4 name 'esp32.uart'")
    assert (2, 1) in changes


def test_led_ativo_baixo_modelo():
    led = LedModel(Periferico("led", "D2", 4, "baixo", "N"))
    t = qemu.GpioTracker(on_change=lambda s, g, l: led.update(s))
    t.write(qemu.GPIO_ENABLE_W1TS, 1 << 4)
    assert led.ativo  # saída a 0 com LED ativo a nível baixo
    t.write(qemu.GPIO_OUT_W1TS, 1 << 4)
    assert not led.ativo


@pytest.mark.skipif(qemu.find_qemu() is None, reason="QEMU da Espressif não instalado")
def test_qemu_arranca_e_para(tmp_path):
    flash = tmp_path / "vazia.bin"
    flash.write_bytes(b"\xff" * firmware.FLASH_SIZE)
    r = qemu.QemuRunner(flash)
    r.start()
    time.sleep(1.0)
    assert r.running(), r.stderr_tail
    r.stop()
    assert not r.running()


@pytest.mark.skipif(qemu.find_qemu() is None, reason="QEMU da Espressif não instalado")
def test_qemu_porta_serie_rom(tmp_path):
    # Mesmo com a flash vazia, a ROM do ESP32 escreve o cabeçalho de arranque.
    flash = tmp_path / "vazia.bin"
    flash.write_bytes(b"\xff" * firmware.FLASH_SIZE)
    lines = []
    r = qemu.QemuRunner(flash, on_serial=lines.append)
    r.start()
    deadline = time.time() + 5
    while time.time() < deadline and not any("rst:" in l for l in lines):
        time.sleep(0.05)
    r.stop()
    assert any(l.startswith("ets ") for l in lines), lines


def test_sketch_do_arduino_e_placa_para_simular(tmp_path):
    from pcbsim import firmware

    s = tmp_path / "Placa_FW"
    s.mkdir()
    assert not firmware.e_sketch(s)
    (s / "Placa_FW.ino").write_text("void setup(){}\nvoid loop(){}\n")
    assert firmware.e_sketch(s)
    fqbn, notas = firmware.fqbn_para_simular(None, "esp32s3", usb=True)
    assert "CDCOnBoot=cdc" in fqbn and not notas
    fqbn, notas = firmware.fqbn_para_simular("esp32:esp32:esp32s3:CDCOnBoot=cdc,FlashSize=8M", "esp32s3", usb=False)
    assert "CDCOnBoot=default" in fqbn and notas


# --- compilação fora da pasta do firmware (PlatformIO falso) ---------------------------

# Em Python, para correr também no Windows (onde um guião de sh não se executa).
PIO_FALSO = r"""# pio falso: compila para $PLATFORMIO_WORKSPACE_DIR (por omissão <projeto>/.pio, como o verdadeiro)
import json
import os
import sys

args = sys.argv[1:]
proj = args[args.index("-d") + 1] if "-d" in args else ""
b = os.path.join(os.environ.get("PLATFORMIO_WORKSPACE_DIR") or os.path.join(proj, ".pio"), "build", "esp32dev")
if args[0] == "run":
    print("Processing esp32dev", flush=True)
    if os.environ.get("PIO_FALHAR"):
        sys.exit("src/main.cpp:3: erro: falta um ;")
    os.makedirs(b, exist_ok=True)
    for nome, conteudo in (("firmware.elf", "elf"), ("firmware.bin", "app"), ("bootloader.bin", "boot"), ("partitions.bin", "part")):
        with open(os.path.join(b, nome), "w") as f:
            f.write(conteudo)
    print("[SUCCESS]", file=sys.stderr)
elif args[0] == "project":
    print("aviso antes do JSON")
    imagens = [{"offset": "0x1000", "path": os.path.join(b, "bootloader.bin")}, {"offset": "0x8000", "path": os.path.join(b, "partitions.bin")}]
    print(json.dumps({"esp32dev": {"prog_path": os.path.join(b, "firmware.elf"), "extra": {"flash_images": imagens, "application_offset": "0x10000"}}}))
"""


@pytest.fixture
def pio_falso(tmp_path, monkeypatch):
    fw = tmp_path / "firmware"
    fw.mkdir()
    (fw / "platformio.ini").write_text("[env:esp32dev]\nplatform = espressif32\nframework = arduino\n")
    guiao = tmp_path / "bin" / "pio_falso.py"
    guiao.parent.mkdir()
    guiao.write_text(PIO_FALSO, encoding="utf-8")
    if os.name == "nt":  # um .cmd que chama o Python com o guião
        pio = guiao.with_name("pio.cmd")
        pio.write_text(f'@"{sys.executable}" "{guiao}" %*\n')
    else:
        pio = guiao.with_name("pio")
        pio.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{guiao}" "$@"\n')
        pio.chmod(0o755)
    monkeypatch.setenv("PCBSIM_PIO", str(pio))
    return fw


def test_compilacao_platformio_fora_da_pasta_do_firmware(tmp_path, pio_falso, monkeypatch):
    from pcbsim import cli

    linhas = []
    out = tmp_path / "projeto" / ".pcbsim"
    flash = cli._build_flash(pio_falso, None, out, log=lambda *_: None, saida=linhas.append)
    assert flash == out / "flash.bin"
    data = flash.read_bytes()
    assert data[0x1000:0x1004] == b"boot" and data[0x8000:0x8004] == b"part" and data[0x10000:0x10003] == b"app"
    # a saída do compilador (stdout e stderr) chega linha a linha
    assert linhas[0] == "Processing esp32dev" and "[SUCCESS]" in linhas
    assert (out / "pio" / "build" / "esp32dev" / "firmware.elf").exists()
    # a pasta do firmware só foi lida (sem .pio nem .pcbsim)
    assert [p.name for p in pio_falso.iterdir()] == ["platformio.ini"]

    monkeypatch.setenv("PIO_FALHAR", "1")
    with pytest.raises(firmware.FirmwareError, match="falta um ;"):
        firmware.build(pio_falso, pasta=tmp_path / "outra", log=lambda *_: None, saida=linhas.append)
    assert linhas[-1] == "src/main.cpp:3: erro: falta um ;"


def test_comando_compilar_escreve_fora_da_pasta_do_firmware(tmp_path, pio_falso, capsys):
    from pcbsim import cli, espaco

    assert cli.main(["compilar", str(pio_falso)]) == 0
    assert (espaco.casa() / "compilar" / "firmware" / "flash.bin").exists()
    assert cli.main(["compilar", str(pio_falso), "-o", str(tmp_path / "aqui")]) == 0
    assert (tmp_path / "aqui" / "flash.bin").exists()
    assert [p.name for p in pio_falso.iterdir()] == ["platformio.ini"]


def test_compilacao_cancelada_para_o_processo():
    import sys

    class Parar(Exception):
        pass

    def parar(_linha):
        raise Parar

    t0 = time.monotonic()
    with pytest.raises(Parar):
        firmware._correr([sys.executable, "-c", "import time; print('a', flush=True); time.sleep(30)"], saida=parar)
    assert time.monotonic() - t0 < 10
