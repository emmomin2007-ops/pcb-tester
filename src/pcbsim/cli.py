"""Linha de comandos do pcbsim.

    pcbsim verificar                      verifica as ferramentas instaladas
    pcbsim instalar-qemu                  descarrega o QEMU da Espressif
    pcbsim importar esquema.kicad_sch     lê o esquemático e mostra o ambiente
    pcbsim compilar pasta_firmware        compila com o PlatformIO e gera a flash
    pcbsim simular pasta_projeto          tudo junto, com a bancada no browser
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import webbrowser
from pathlib import Path

from . import __version__, board, firmware, kicad, qemu


def _print_ambiente(nl, amb) -> None:
    print(f"Esquemático: {nl.source}")
    print(f"  {len(nl.components)} componentes, {len(nl.nets)} nets")
    if amb.mcu:
        print(f"  MCU: {amb.mcu.ref} ({amb.mcu.modelo}), {len(amb.mcu.gpio_por_pino)} pinos GPIO")
    for p in amb.perifericos:
        extra = ""
        if "resistencia" in p.detalhes:
            r = p.detalhes["resistencia"]
            extra = f" via {r['ref']} ({r['valor']})"
        print(f"  Periférico: {p.ref} {p.tipo} no GPIO{p.gpio}{extra}, ativo a nível {p.ativo}")
    for a in amb.avisos:
        print(f"  [{a.gravidade}] {a.mensagem}")


def find_project(path: Path) -> tuple[Path, Path]:
    """Numa pasta de projeto, encontra o esquemático e a pasta do firmware."""
    sch = sorted(path.glob("*.kicad_sch"))
    if not sch:
        raise SystemExit(f"Não encontrei nenhum .kicad_sch em {path}")
    if len(sch) > 1:
        # Com várias folhas, o esquemático principal tem o nome do .kicad_pro.
        pro = sorted(path.glob("*.kicad_pro"))
        main = [s for s in sch if pro and s.stem == pro[0].stem]
        sch = main or sch
    fw = next((d for d in [path / "firmware", path] if (d / "platformio.ini").exists()), None)
    if fw is None:
        fw = next((p.parent for p in path.rglob("platformio.ini")), None)
    if fw is None:
        raise SystemExit(f"Não encontrei o firmware (platformio.ini) em {path}")
    return sch[0], fw


def cmd_verificar(args) -> int:
    ok = True
    cli = kicad.find_kicad_cli()
    print(f"KiCad (kicad-cli): {cli or 'não encontrado (usa-se o leitor próprio, só uma folha)'}")
    try:
        print(f"PlatformIO: {firmware.find_pio()}")
    except firmware.FirmwareError as e:
        ok = False
        print(f"PlatformIO: {e}")
    exe = qemu.find_qemu()
    if not exe:
        ok = False
        print("QEMU: não encontrado; corre `pcbsim instalar-qemu`")
    else:
        try:
            print(f"QEMU: {exe} ({qemu.check_qemu(exe)})")
        except qemu.QemuError as e:
            ok = False
            print(f"QEMU: {e}")
    return 0 if ok else 1


def cmd_instalar_qemu(args) -> int:
    exe = qemu.install_qemu()
    print(qemu.check_qemu(exe))
    return 0


def cmd_importar(args) -> int:
    nl = kicad.load(args.esquema, use_kicad_cli=False if args.sem_kicad_cli else None)
    amb = board.analyse(nl)
    _print_ambiente(nl, amb)
    if args.saida:
        Path(args.saida).write_text(json.dumps(amb.to_dict(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"Ambiente guardado em {args.saida}")
    if args.netlist:
        print(json.dumps(nl.to_dict(), indent=2, ensure_ascii=False))
    return 0


def _build_flash(fw_dir: Path, env: str | None, out_dir: Path) -> Path:
    b = firmware.build(fw_dir, env)
    out_dir.mkdir(parents=True, exist_ok=True)
    flash = firmware.merge_flash(b.images, out_dir / "flash.bin")
    print(f"Firmware: {b.elf}")
    print(f"Imagem de flash: {flash}")
    return flash


def cmd_compilar(args) -> int:
    fw = Path(args.firmware)
    _build_flash(fw, args.env, fw / ".pcbsim")
    return 0


def cmd_simular(args) -> int:
    from .sim import Simulacao

    proj = Path(args.projeto).resolve()
    sch, fw = find_project(proj)
    work = proj / ".pcbsim"
    work.mkdir(exist_ok=True)

    nl = kicad.load(sch, use_kicad_cli=False if args.sem_kicad_cli else None)
    amb = board.analyse(nl)
    _print_ambiente(nl, amb)
    (work / "ambiente.json").write_text(json.dumps(amb.to_dict(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if amb.mcu is None:
        return 1

    flash = Path(args.flash) if args.flash else _build_flash(fw, args.env, work)
    sim = Simulacao(amb, flash)

    def show(ev):
        if ev.tipo == "periferico":
            d = ev.dados
            print(f"[{ev.t:7.3f}s] {d['ref']} {d['texto']}")
        elif ev.tipo == "serie" and args.serie:
            print(f"[{ev.t:7.3f}s] série: {ev.dados['linha']}")

    sim.listeners.append(show)
    httpd = None
    if not args.sem_interface:
        from .server import serve

        httpd = serve(sim, port=args.porta)
        url = f"http://127.0.0.1:{args.porta}/"
        print(f"Bancada: {url}")
        webbrowser.open(url)

    sim.start()
    try:
        if args.duracao:
            sim.wait(args.duracao)
        else:
            while sim.runner.running():
                time.sleep(0.2)
    except KeyboardInterrupt:
        pass
    finally:
        sim.stop()
        if httpd:
            httpd.shutdown()
    if not sim.runner.running() and sim.runner.proc and sim.runner.proc.returncode not in (0, -15, None):
        print("O QEMU terminou com erro:\n" + "\n".join(sim.runner.stderr_tail), file=sys.stderr)
    resumo = {m.p.ref: m.transicoes for m in sim.models}
    print(f"Resumo: {resumo}")
    if args.esperar_transicoes and any(n < args.esperar_transicoes for n in resumo.values()):
        return 2
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="pcbsim", description="Simulador de PCBs com firmware real (fase 0)")
    ap.add_argument("--version", action="version", version=f"pcbsim {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("verificar", help="verifica KiCad, PlatformIO e QEMU")
    s.set_defaults(fn=cmd_verificar)

    s = sub.add_parser("instalar-qemu", help="descarrega o QEMU da Espressif para ~/.pcbsim")
    s.set_defaults(fn=cmd_instalar_qemu)

    s = sub.add_parser("importar", help="lê um esquemático KiCad e mostra o ambiente")
    s.add_argument("esquema")
    s.add_argument("-o", "--saida", help="guarda o ambiente em JSON")
    s.add_argument("--netlist", action="store_true", help="mostra a netlist completa")
    s.add_argument("--sem-kicad-cli", action="store_true", help="usa sempre o leitor próprio")
    s.set_defaults(fn=cmd_importar)

    s = sub.add_parser("compilar", help="compila o firmware com o PlatformIO")
    s.add_argument("firmware")
    s.add_argument("-e", "--env")
    s.set_defaults(fn=cmd_compilar)

    s = sub.add_parser("simular", help="importa, compila e corre a placa")
    s.add_argument("projeto", help="pasta com o .kicad_sch e o firmware")
    s.add_argument("-e", "--env")
    s.add_argument("--flash", help="usa esta imagem de flash em vez de compilar")
    s.add_argument("--duracao", type=float, help="segundos a simular (por omissão, até Ctrl+C)")
    s.add_argument("--sem-interface", action="store_true", help="não abre a bancada no browser")
    s.add_argument("--serie", action="store_true", help="mostra a porta série no terminal")
    s.add_argument("--porta", type=int, default=8765)
    s.add_argument("--sem-kicad-cli", action="store_true")
    s.add_argument("--esperar-transicoes", type=int, help="falha (código 2) se algum periférico mudar menos vezes")
    s.set_defaults(fn=cmd_simular)

    args = ap.parse_args(argv)
    try:
        return args.fn(args)
    except (kicad.KicadError, firmware.FirmwareError, qemu.QemuError) as e:
        print(f"Erro: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
