#!/usr/bin/env python3
"""Teste do Renode no Mac (1-2 dias), antes de o integrar como segundo motor do pcbsim.

Responde às perguntas do plano (docs/planos/2026-12-04-plano-stm32-instrumentos-termica.md):
  1. O Renode corre nativo neste Mac? Que versão, quanto ocupa (com o .NET)?
  2. Um blink para STM32F4 (PlatformIO) arranca e o LED do PD12 muda?
  3. Dá para andar em passos de 1 ms de tempo virtual (`emulation RunFor`), como o
     relógio por passos do QEMU? Quanto custa cada passo em tempo real?
  4. A UART chega cá fora?

    python3 scripts/teste-renode/teste_renode.py            (tudo)
    python3 scripts/teste-renode/teste_renode.py --sem-compilar --elf <firmware.elf>

Escreve ~/.pcbsim/teste-renode/relatorio.json e um resumo no terminal. O firmware é
compilado com o workspace do PlatformIO em ~/.pcbsim/teste-renode/pio (nunca nesta pasta).
Não muda nada no pcbsim.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

AQUI = Path(__file__).resolve().parent
TRABALHO = Path(os.environ.get("PCBSIM_CASA") or Path.home() / ".pcbsim").expanduser() / "teste-renode"
PROMPT = re.compile(rb"\((?:monitor|machine-\d+|[\w-]+)\) ?$")
CANDIDATOS = [
    "/Applications/Renode.app/Contents/MacOS/macos_run.command",
    "/Applications/Renode.app/Contents/MacOS/renode",
    "/opt/homebrew/bin/renode",
    "/usr/local/bin/renode",
]


def encontrar_renode() -> list[str] | None:
    if os.environ.get("RENODE"):
        return [os.environ["RENODE"]]
    no_path = shutil.which("renode")
    if no_path:
        return [no_path]
    for c in CANDIDATOS:
        if Path(c).exists():
            return ["sh", c] if c.endswith(".command") else [c]
    return None


def tamanho(caminho: Path) -> str:
    try:
        return subprocess.run(["du", "-sh", str(caminho)], capture_output=True, text=True, check=True).stdout.split()[0]
    except (subprocess.CalledProcessError, OSError, IndexError):
        return "?"


def compilar() -> Path:
    pio = os.environ.get("PCBSIM_PIO") or shutil.which("pio") or shutil.which("platformio")
    if not pio:
        sys.exit("Falta o PlatformIO (pio). Instala-o ou dá PCBSIM_PIO=<caminho>.")
    env = dict(os.environ, PLATFORMIO_WORKSPACE_DIR=str(TRABALHO / "pio"))
    print("== a compilar o blink (STM32F4DISCOVERY, Arduino); na 1.ª vez descarrega a plataforma ststm32")
    t = time.monotonic()
    subprocess.run([pio, "run", "-d", str(AQUI / "firmware")], env=env, check=True)
    elf = TRABALHO / "pio" / "build" / "disco_f407vg" / "firmware.elf"
    if not elf.exists():
        sys.exit(f"Não encontrei o {elf}")
    print(f"   compilado em {time.monotonic() - t:.0f} s: {elf}")
    return elf


class Monitor:
    """O monitor do Renode por TCP (renode -P <porta>)."""

    def __init__(self, porta: int, espera: float = 60.0):
        fim = time.monotonic() + espera
        while True:
            try:
                self.s = socket.create_connection(("127.0.0.1", porta), timeout=5)
                break
            except OSError:
                if time.monotonic() > fim:
                    raise
                time.sleep(0.3)
        self.s.settimeout(120)
        self._ler()  # boas-vindas e prompt

    def _ler(self) -> str:
        buf = b""
        while True:
            parte = self.s.recv(65536)
            if not parte:
                break
            buf += parte
            limpo = re.sub(rb"\x1b\[[0-9;]*[A-Za-z]|\xff[\xfb-\xfe].|\r", b"", buf).rstrip()
            if PROMPT.search(limpo):
                break
        return re.sub(r"\x1b\[[0-9;]*[A-Za-z]|\r", "", buf.decode("utf-8", "replace"))

    def cmd(self, c: str) -> str:
        self.s.sendall(c.encode() + b"\n")
        resp = self._ler()
        linhas = [x for x in resp.splitlines() if x.strip() and not PROMPT.search(x.strip().encode()) and x.strip() != c]
        return "\n".join(linhas).strip()


def porta_livre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sem-compilar", action="store_true")
    ap.add_argument("--elf", type=Path)
    ap.add_argument("--passos", type=int, default=2000, help="passos de 1 ms (por omissão 2000 = 2 s virtuais)")
    ap.add_argument("--systick-hz", type=int, default=168_000_000,
                    help="relógio do SysTick no Renode (o core Arduino põe o F407 a 168 MHz)")
    args = ap.parse_args()
    TRABALHO.mkdir(parents=True, exist_ok=True)
    rel: dict = {"mac": platform.platform(), "maquina": platform.machine(), "data": time.strftime("%Y-%m-%d %H:%M")}

    renode = encontrar_renode()
    if renode is None:
        print("Não encontrei o Renode. No Mac: descarrega o .dmg em https://github.com/renode/renode/releases "
              "(renode_<versão>.dmg), arrasta para Aplicações e corre outra vez (ou RENODE=<caminho>).")
        return 1
    rel["renode"] = " ".join(renode)
    try:
        ajuda = subprocess.run(renode + ["--help"], capture_output=True, text=True, timeout=120, check=False).stdout
        versao = subprocess.run(renode + ["--version"], capture_output=True, text=True, timeout=120, check=False).stdout.strip()
    except subprocess.TimeoutExpired:
        ajuda, versao = "", "?"
    rel["versao"] = versao.splitlines()[0].strip() if versao else "?"  # 1.ª linha: "Renode vX.Y.Z"
    app = Path("/Applications/Renode.app")
    rel["tamanho"] = tamanho(app) if app.exists() else tamanho(Path(renode[-1]).resolve().parent)
    print(f"== Renode: {rel['versao']} ({rel['renode']}), {rel['tamanho']}")

    elf = args.elf or (None if args.sem_compilar else compilar())
    if elf is None:
        sys.exit("Com --sem-compilar dá --elf <firmware.elf>")
    rel["elf"] = str(elf)

    porta = porta_livre()
    sem_janela = "--disable-gui" if "--disable-gui" in ajuda else "--disable-xwt"
    registo = open(TRABALHO / "renode.log", "w")
    t0 = time.monotonic()
    proc = subprocess.Popen(renode + [sem_janela, "-P", str(porta)], stdout=registo, stderr=subprocess.STDOUT)
    try:
        mon = Monitor(porta)
        rel["arranque_s"] = round(time.monotonic() - t0, 2)
        print(f"== monitor na porta {porta} ({rel['arranque_s']} s até responder)")
        uart_txt = TRABALHO / "uart.txt"
        uart_txt.unlink(missing_ok=True)
        for c in ("mach create", "machine LoadPlatformDescription @platforms/boards/stm32f4_discovery-kit.repl", f"sysbus LoadELF @{elf}"):
            r = mon.cmd(c)
            print(f"   {c}  {r[:200]}")
            if "error" in r.lower() or "could not" in r.lower():
                rel["erro"] = f"{c}: {r}"
                raise RuntimeError(rel["erro"])
        # O stm32f4.repl do Renode traz o SysTick a 72 MHz, mas o core Arduino põe o F407
        # a 168 MHz (HSE 8 MHz + PLL): sem isto cada delay(250) dura 583 ms virtuais.
        r = mon.cmd(f"sysbus.nvic Frequency {args.systick_hz}")
        rel["systick_hz"] = args.systick_hz if not r else f"{args.systick_hz} ({r[:120]})"
        for uart in ("sysbus.usart2", "sysbus.uart2"):
            r = mon.cmd(f"{uart} CreateFileBackend @{uart_txt} true")
            if "error" not in r.lower() and "no such" not in r.lower():
                rel["uart"] = uart
                break
        else:
            rel["uart"] = f"sem backend de ficheiro ({r[:120]})"
        led = "sysbus.gpioPortD.UserLED State"
        rel["led_inicial"] = mon.cmd(led)

        # Passos de 1 ms, como o relógio do pcbsim: anda, para, lê o LED.
        print(f"== {args.passos} passos de 1 ms (emulation RunFor)")
        mudancas, ultimo, t_passos = [], None, []
        inicio = time.monotonic()
        for k in range(args.passos):
            a = time.monotonic()
            mon.cmd('emulation RunFor "00:00:00.001"')
            t_passos.append(time.monotonic() - a)
            estado = mon.cmd(led).strip().lower()
            if estado != ultimo:
                mudancas.append(((k + 1) * 1e-3, estado))
                ultimo = estado
        real = time.monotonic() - inicio
        rel["passos"] = args.passos
        rel["passos_real_s"] = round(real, 3)
        rel["passo_medio_ms"] = round(1000 * sum(t_passos) / len(t_passos), 3)
        rel["passo_max_ms"] = round(1000 * max(t_passos), 3)
        rel["led_mudancas"] = mudancas[:40]
        subidas = [t for t, e in mudancas if e == "true"]
        if len(subidas) >= 2:
            rel["led_periodo_virtual_ms"] = round(1000 * (subidas[-1] - subidas[0]) / (len(subidas) - 1), 2)

        # Velocidade sem parar: 2 s virtuais de uma vez.
        a = time.monotonic()
        mon.cmd('emulation RunFor "00:00:02"')
        rel["corrida_2s_real_s"] = round(time.monotonic() - a, 3)
        rel["tempo_virtual"] = mon.cmd("machine ElapsedVirtualTime") or mon.cmd("emulation GetTimeSourceInfo")
        time.sleep(0.5)
        rel["uart_saida"] = uart_txt.read_text(errors="replace")[-400:] if uart_txt.exists() else ""
        mon.cmd("quit")
    except Exception as e:  # noqa: BLE001 — o relatório guarda o que correu mal
        rel.setdefault("erro", f"{type(e).__name__}: {e}")
    finally:
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        registo.close()

    (TRABALHO / "relatorio.json").write_text(json.dumps(rel, ensure_ascii=False, indent=1))
    print("\n== resumo")
    for k in ("versao", "tamanho", "arranque_s", "passo_medio_ms", "passo_max_ms", "passos_real_s", "led_periodo_virtual_ms",
              "corrida_2s_real_s", "uart", "erro"):
        if k in rel:
            print(f"   {k}: {rel[k]}")
    if rel.get("uart_saida"):
        completas = rel["uart_saida"].splitlines()[:-1] or rel["uart_saida"].splitlines()  # a última pode ir a meio
        print("   UART (fim):", completas[-1].strip() if completas else "")
    print(f"\nRelatório: {TRABALHO / 'relatorio.json'} (registo do Renode em {TRABALHO / 'renode.log'})")
    return 1 if "erro" in rel else 0


if __name__ == "__main__":
    sys.exit(main())
