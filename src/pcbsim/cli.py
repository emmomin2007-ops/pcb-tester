"""Linha de comandos do pcbsim.

    pcbsim verificar                      verifica as ferramentas instaladas
    pcbsim instalar-qemu                  descarrega o QEMU da Espressif
    pcbsim importar esquema.kicad_sch     lê o esquemático e mostra o ambiente
    pcbsim compilar pasta_firmware        compila com o PlatformIO e gera a flash
    pcbsim simular pasta_projeto          tudo junto, com a PCB em 3D numa janela própria
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from . import __version__, board, firmware, kicad, qemu


def _print_ambiente(nl, amb, ver=None) -> None:
    print(f"Esquemático: {nl.source}")
    print(f"  {len(nl.components)} componentes, {len(nl.nets)} nets")
    if ver is not None:
        erros = sum(1 for e in ver.erros if e.gravidade == "erro")
        print(f"  Cobre da PCB: {ver.ilhas} ilhas de cobre, {erros} erro(s) de ligação; a simulação usa as ligações do cobre")
    if amb.alimentacao:
        print(f"  SEM ALIMENTAÇÃO: {amb.alimentacao}")
    if amb.mcu:
        print(f"  MCU: {amb.mcu.ref} ({amb.mcu.modelo}), {len(amb.mcu.gpio_por_pino)} pinos GPIO")
    if amb.pecas or amb.nao_reconhecidas:
        print(f"  Biblioteca: {len(amb.pecas)} peças reconhecidas, {len(amb.nao_reconhecidas)} por descrever")
    if amb.rails:
        print("  Alimentação: " + ", ".join(f"{n.lstrip('/')} {v:g} V" for n, v in sorted(amb.rails.items()) if v))
    from .eletrico import resumo_texto

    for p in amb.perifericos:
        extra = ""
        num = resumo_texto(p)
        if "resistencia" in p.detalhes:
            r = p.detalhes["resistencia"]
            extra = f" via {r['ref']} ({r['valor']})"
        onde = "na placa" if p.local == "placa" else f"externo, no conector {p.conector}"
        if p.detalhes.get("avaria"):
            print(f"  Periférico: {p.ref} {p.tipo} NÃO FUNCIONA na placa ({onde})")
        elif p.gpio < 0 and p.tipo == "led":
            print(f"  Periférico: {p.ref} LED de alimentação{extra}, sempre aceso ({onde})")
        elif p.tipo in ("fonte", "bateria"):
            print(f"  Periférico: {p.tipo} de {p.detalhes['tensao_v']:g} V ({onde})")
        elif p.ativo in ("nunca", "sempre"):
            print(f"  Periférico: {p.ref} {p.tipo} no GPIO{p.gpio}{extra}, {'NUNCA LIGA' if p.ativo == 'nunca' else 'SEMPRE LIGADO'} ({onde})")
        else:
            print(f"  Periférico: {p.ref} {p.tipo} no GPIO{p.gpio}{extra}, ativo a nível {p.ativo}{' · ' + num if num else ''} ({onde})")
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


def build_environment(nl, sch: Path, usar_cobre: bool = True):
    """Ambiente a partir do cobre da PCB (quando há .kicad_pcb) e da biblioteca de peças.

    1. ligações: cobre da PCB, ou o esquemático se não houver PCB;
    2. peças: reconhecidas pela biblioteca (projeto, utilizador, pcbsim);
    3. elétrico: árvore de alimentação e circuito de cada GPIO resolvido com os
       valores da biblioteca, que decide o estado real de cada periférico.
    """
    from . import biblioteca, eletrico

    bib = biblioteca.Biblioteca.carregar(Path(sch).parent)
    pcb = find_pcb(Path(sch)) if usar_cobre else None
    if pcb is None:
        amb, ver, usada = board.analyse(nl, bib), None, nl
    else:
        from . import cobre

        amb, ver = cobre.environment(nl, pcb, bib)
        usada = ver.netlist
    amb.pecas, amb.nao_reconhecidas = bib.relatorio(usada)
    if amb.nao_reconhecidas:
        lista = ", ".join(f"{r} ({usada.components[r].value})" if usada.components[r].value else r for r in amb.nao_reconhecidas)
        amb.avisos.append(
            board.Aviso("info", f"Peças sem ficha na biblioteca (não entram na simulação elétrica): {lista}.", amb.nao_reconhecidas, "biblioteca")
        )
    res = eletrico.analyse(usada, bib, amb)
    eletrico.apply(amb, usada, bib, res)
    amb.rails = {k: round(v, 3) for k, v in res.rails.items()}
    vistos = {a.mensagem for a in amb.avisos}
    novos = [a for a in res.avisos if a.mensagem not in vistos]
    amb.avisos = [a for a in amb.avisos if a.gravidade == "erro"] + [a for a in novos if a.gravidade == "erro"] + [
        a for a in amb.avisos + novos if a.gravidade != "erro" and (a in novos or a in amb.avisos)
    ]
    if amb.alimentacao and not any(a.mensagem == amb.alimentacao for a in amb.avisos):
        amb.avisos.insert(0, board.Aviso("erro", amb.alimentacao, [amb.mcu.ref] if amb.mcu else [], "alimentacao"))
    return amb, ver, pcb


def cmd_importar(args) -> int:
    nl = kicad.load(args.esquema, use_kicad_cli=False if args.sem_kicad_cli else None)
    amb, ver, _ = build_environment(nl, Path(args.esquema), not args.so_esquema)
    _print_ambiente(nl, amb, ver)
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


def open_window(url: str, title: str, on_closed) -> bool:
    """Abre a janela da app (pywebview). Devolve False se o pywebview não estiver instalado."""
    try:
        import webview  # pywebview
    except ImportError:
        return False
    win = webview.create_window(title, url, width=1440, height=900, min_size=(960, 620), background_color="#111214")
    win.events.closed += on_closed
    webview.start()  # bloqueia até a janela fechar (tem de correr na thread principal no macOS)
    return True


def cmd_simular(args) -> int:
    from .sim import Simulacao

    proj = Path(args.projeto).resolve()
    sch, fw = find_project(proj)
    work = proj / ".pcbsim"
    work.mkdir(exist_ok=True)

    nl = kicad.load(sch, use_kicad_cli=False if args.sem_kicad_cli else None)
    amb, ver, pcb = build_environment(nl, sch, not args.so_esquema)
    _print_ambiente(nl, amb, ver)
    (work / "ambiente.json").write_text(json.dumps(amb.to_dict(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if amb.mcu is None:
        return 1

    placa = None
    pcb = pcb or find_pcb(sch)
    if pcb:
        from . import kicad_pcb

        placa = kicad_pcb.parse_pcb(pcb)
        print(f"Placa: {pcb.name} ({len(placa['componentes'])} componentes)")
    elif not args.sem_interface:
        print("Aviso: não há .kicad_pcb ao lado do esquemático; a vista 3D fica vazia.")

    flash = Path(args.flash) if args.flash else _build_flash(fw, args.env, work)
    sim = Simulacao(amb, flash, placa=placa, nome=proj.name)

    def show(ev):
        if ev.tipo == "periferico":
            d = ev.dados
            print(f"[{ev.t:7.3f}s] {d['ref']} {d['texto']}")
        elif ev.tipo == "serie" and args.serie:
            print(f"[{ev.t:7.3f}s] série: {ev.dados['linha']}")

    sim.listeners.append(show)
    httpd = None
    sim.start()
    try:
        if not args.sem_interface:
            from .server import serve

            httpd = serve(sim, port=args.porta)
            url = f"http://127.0.0.1:{httpd.server_address[1]}/"
            if not open_window(url, f"{proj.name} — pcbsim", lambda: sim.stop()):
                print("A janela precisa do pywebview: pip install pywebview", file=sys.stderr)
                print(f"(Enquanto isso, a interface está em {url})")
                while sim.runner.running():
                    time.sleep(0.2)
        elif args.duracao:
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
    resumo = {m.p.ref: m.transicoes for m in sim.models if hasattr(m, "transicoes")}
    print(f"Resumo: {resumo}")
    # Periféricos que deviam mudar: os comandados por GPIO e os que o cobre deixou sem ligação.
    mudam = [m for m in sim.models if m.p.gpio >= 0 or m.p.detalhes.get("avaria")]
    if amb.alimentacao:
        print(f"A placa não arranca: {amb.alimentacao}")
    if args.esperar_transicoes:
        poucas = [m for m in mudam if m.transicoes < args.esperar_transicoes]
        if poucas:
            print(f"Falhou: esperava pelo menos {args.esperar_transicoes} mudanças em cada periférico.")
            for m in poucas:
                porque = f" (não funciona: {m.p.detalhes['avaria']})" if m.p.detalhes.get("avaria") else ""
                print(f"  {m.p.ref}: {m.transicoes} mudança(s){porque}")
            return 2
    return 0


def find_pcb(sch: Path) -> Path | None:
    same = sch.with_suffix(".kicad_pcb")
    if same.exists():
        return same
    others = sorted(sch.parent.glob("*.kicad_pcb"))
    return others[0] if others else None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="pcbsim", description="Simulador de PCBs com o firmware real do MCU")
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
    s.add_argument("--so-esquema", action="store_true", help="ignora o cobre da PCB (ligações só do esquemático)")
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
    s.add_argument("--sem-interface", action="store_true", help="não abre a janela (só terminal)")
    s.add_argument("--serie", action="store_true", help="mostra a porta série no terminal")
    s.add_argument("--porta", type=int, default=0, help="porta interna da interface (0 = livre)")
    s.add_argument("--sem-kicad-cli", action="store_true")
    s.add_argument("--so-esquema", action="store_true", help="ignora o cobre da PCB (ligações só do esquemático)")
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
