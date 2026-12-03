"""Arranque do pcbsim como aplicação do macOS (PCBSim.app), sem Terminal.

    PCBSim.app/Contents/MacOS/PCBSim                  executável (Python embutido)
    PCBSim.app/Contents/Resources/python              Python com o pcbsim e as dependências
    PCBSim.app/Contents/Resources/ferramentas         QEMU com o patch, arduino-cli, pio

O que faz, por esta ordem:

1. recebe o .pcb_sim do Finder (duplo clique ou arrastar para o ícone); aberta
   sem ficheiro, mostra a janela Início (lista de projetos, importar do KiCad);
2. mostra uma janela de progresso enquanto lê a placa e compila o firmware (a
   primeira compilação pode descarregar a toolchain do PlatformIO ou o core
   esp32 do arduino-cli);
3. passa ao `pcbsim simular` de sempre, com a janela 3D;
4. um erro aparece num alerta, e tudo o que o pcbsim escreve fica em
   ~/Library/Logs/pcbsim/pcbsim.log.

Também corre fora do .app (`python -m pcbsim.app_mac [ficheiro]`), com as
ferramentas que o pcbsim encontra sozinho.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import traceback
from pathlib import Path

REGISTO = Path.home() / "Library" / "Logs" / "pcbsim" / "pcbsim.log"
URL_CORE_ESP32 = "https://espressif.github.io/arduino-esp32/package_esp32_index.json"


def recursos() -> Path | None:
    """Contents/Resources do PCBSim.app, quando se corre de dentro dele."""
    exe = Path(sys.executable).resolve()
    if exe.parent.name == "MacOS" and exe.parent.parent.name == "Contents":
        return exe.parent.parent / "Resources"
    return None


def preparar_ambiente() -> None:
    """Ferramentas do .app nas variáveis do pcbsim e um PATH de Terminal (o Finder dá um PATH mínimo)."""
    os.environ.pop("PYTHONHOME", None)  # do lançador; não passar a outros Pythons (toolchains)
    res = recursos()
    if res is not None:
        f = res / "ferramentas"
        for var, caminho in (
            ("PCBSIM_QEMU", f / "qemu" / "bin" / "qemu-system-xtensa"),
            ("PCBSIM_PIO", f / "bin" / "pio"),
            ("PCBSIM_ARDUINO_CLI", f / "bin" / "arduino-cli"),
        ):
            if caminho.exists() and not os.environ.get(var):
                os.environ[var] = str(caminho)
        extra = [str(f / "bin")]
    else:
        extra = []
    extra += ["/opt/homebrew/bin", "/usr/local/bin", "/Applications/KiCad/KiCad.app/Contents/MacOS"]
    atual = os.environ.get("PATH", "/usr/bin:/bin:/usr/sbin:/sbin").split(":")
    os.environ["PATH"] = ":".join(extra + [p for p in atual if p not in extra])


class _Saida:
    """stdout/stderr para o ficheiro de registo e, se houver, para a janela de progresso."""

    def __init__(self, ficheiro, original=None):
        self.f, self.original, self.ouvinte = ficheiro, original, None

    def write(self, s):
        self.f.write(s)
        self.f.flush()
        if self.ouvinte is not None and s:
            self.ouvinte(s)
        if self.original is not None:
            try:
                self.original.write(s)
            except (OSError, ValueError):
                pass
        return len(s)

    def flush(self):
        self.f.flush()

    def isatty(self):
        return False


def _redirecionar() -> list[_Saida]:
    REGISTO.parent.mkdir(parents=True, exist_ok=True)
    f = open(REGISTO, "a", encoding="utf-8", buffering=1)
    import time

    f.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} · pcbsim {sys.argv[1:]} =====\n")
    tty = sys.stdout is not None and sys.stdout.isatty()
    saidas = [_Saida(f, sys.stdout if tty else None), _Saida(f, sys.stderr if tty else None)]
    sys.stdout, sys.stderr = saidas
    return saidas


def _correr(cmd: list[str], log) -> int:
    """Corre um comando e passa a saída, linha a linha, ao `log`."""
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
    for linha in p.stdout:
        log(linha.rstrip())
    return p.wait()


def garantir_core_arduino(log=print) -> None:
    """Instala o core esp32 do arduino-cli se faltar (só na primeira vez, uns minutos)."""
    from . import firmware

    cli = firmware.find_arduino_cli()
    r = subprocess.run([cli, "core", "list"], capture_output=True, text=True)
    if any(linha.split()[:1] == ["esp32:esp32"] for linha in r.stdout.splitlines()):
        return
    log("A instalar o core esp32 do Arduino (só da primeira vez; pode demorar alguns minutos)...")
    for passo in (["core", "update-index"], ["core", "install", "esp32:esp32"]):
        if _correr([cli, *passo, "--additional-urls", URL_CORE_ESP32], log) != 0:
            raise firmware.FirmwareError("não consegui instalar o core esp32 do arduino-cli (ver o registo)")


def compilar(alvo: str) -> str | None:
    """Lê o projeto e compila o firmware. Devolve a imagem de flash, ou None se o
    `simular` a deve tratar sozinho (já há flash no .pcb_sim, ou não há MCU)."""
    from . import cli, firmware, kicad

    cfg, sch, pcb, fw, usar_cobre = cli.carregar_projeto(alvo)
    print(f"Projeto: {cfg.caminho or cfg.pasta}")
    if cfg.flash and cfg.flash_path and cfg.flash_path.exists():
        return None
    nl = kicad.load(sch)
    amb, _, _, _ = cli._build(nl, sch, usar_cobre, cfg, pcb)
    if amb.mcu is None or fw is None:
        return None  # o `simular` explica o que falta
    if firmware.e_sketch(fw) and not (fw / "platformio.ini").exists():
        garantir_core_arduino()
    work = cfg.pasta / ".pcbsim"
    work.mkdir(exist_ok=True)
    return str(cli._build_flash(fw, cfg.env or None, work, amb.mcu.familia))


def _no_espaco(alvo: str) -> str:
    """Uma pasta do KiCad sem .pcb_sim arrastada para o ícone é importada para o espaço
    de trabalho (a pasta da placa só é lida; os builds ficam em ~/Documents/pcbsim-placas)."""
    from . import espaco, projeto_sim

    p = Path(alvo)
    if not (p.is_dir() or p.suffix == ".kicad_pro") or (p.is_dir() and projeto_sim.encontrar(p)):
        return alvo
    esp = espaco.Espaco.carregar()
    novo = esp.importar_kicad(p)
    esp.guardar()
    print(f"Projeto importado para {novo['placas'][0]['pcb_sim']}")
    return novo["placas"][0]["pcb_sim"]


def _ganchos_pywebview() -> None:
    """Liga as janelas do pywebview (Início e simulação) ao .app.

    - um .pcb_sim aberto no Finder com uma janela aberta: como o "Abrir…" da janela;
    - os recomeços por execv (Abrir…, Início, escolher um projeto) voltam a passar
      por aqui, para ter a janela de progresso da compilação.
    """
    import objc
    import AppKit
    from webview.platforms import cocoa

    from . import cli, inicio

    janelas: list = []
    for classe in (cli.Janela, inicio.Api):
        original = classe.__init__

        def init(self, *a, _original=original, **k):
            _original(self, *a, **k)
            janelas.append(self)

        classe.__init__ = init

    def abrir_outro(self, _app, nomes):
        _app.replyToOpenOrPrint_(AppKit.NSApplicationDelegateReplySuccess)
        if janelas and janelas[-1]._win is not None:
            janelas[-1].reabrir = str(nomes[0])
            janelas[-1]._win.destroy()

    objc.classAddMethods(cocoa.BrowserView.AppDelegate, [objc.selector(abrir_outro, selector=b"application:openFiles:", signature=b"v@:@@")])

    os_execv = os.execv

    def execv(exe, args):
        if list(args[1:4]) == ["-m", "pcbsim", "simular"]:
            args = [exe, "-m", "pcbsim.app_mac", *args[4:]]
        elif list(args[1:4]) == ["-m", "pcbsim", "inicio"]:
            args = [exe, "-m", "pcbsim.app_mac"]
        os_execv(exe, args)

    os.execv = execv


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    preparar_ambiente()
    saidas = _redirecionar()

    import AppKit
    import Foundation
    import objc
    from PyObjCTools import AppHelper

    app = AppKit.NSApplication.sharedApplication()
    app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyRegular)
    estado = {"ficheiros": [a for a in argv if not a.startswith("-psn_")], "flash": None, "erro": None, "fase": 1, "lancada": False, "feito": False}

    def parar():
        app.stop_(None)
        # o stop_ só se nota depois do próximo evento
        ev = AppKit.NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_(
            AppKit.NSEventTypeApplicationDefined, Foundation.NSMakePoint(0, 0), 0, 0, 0, None, 0, 0, 0
        )
        app.postEvent_atStart_(ev, True)

    def alerta(titulo: str, texto: str) -> None:
        a = AppKit.NSAlert.alloc().init()
        a.setMessageText_(titulo)
        a.setInformativeText_(texto[-3000:])
        a.addButtonWithTitle_("OK")
        a.addButtonWithTitle_("Ver o registo")
        app.activateIgnoringOtherApps_(True)
        if a.runModal() == AppKit.NSAlertSecondButtonReturn:
            subprocess.run(["open", "-a", "Console", str(REGISTO)])

    def menu():
        barra = AppKit.NSMenu.alloc().init()
        item = AppKit.NSMenuItem.alloc().init()
        barra.addItem_(item)
        sub = AppKit.NSMenu.alloc().init()
        sub.addItemWithTitle_action_keyEquivalent_("Sair do pcbsim", "terminate:", "q")
        item.setSubmenu_(sub)
        app.setMainMenu_(barra)

    # --- 1. que projeto abrir -------------------------------------------------
    class Delegado(AppKit.NSObject):
        def application_openFiles_(self, _app, nomes):
            estado["ficheiros"] += [str(n) for n in nomes]
            _app.replyToOpenOrPrint_(AppKit.NSApplicationDelegateReplySuccess)
            if estado["lancada"] and estado["fase"] == 1:  # ao arrancar, o applicationDidFinishLaunching_ é que pára
                parar()

        def applicationDidFinishLaunching_(self, _n):
            # Com um ficheiro do Finder, o application:openFiles: chega antes disto.
            estado["lancada"] = True
            if estado["ficheiros"]:
                parar()
                return
            parar()  # sem ficheiro: a janela Início (lista de projetos) escolhe

        def applicationShouldTerminate_(self, _app):
            return AppKit.NSTerminateNow

    delegado = Delegado.alloc().init()
    app.setDelegate_(delegado)
    menu()
    app.run()
    _ganchos_pywebview()
    if not estado["ficheiros"]:
        from . import inicio

        return inicio.main()  # escolhido um projeto, recomeça (execv) com esse ficheiro
    alvo = estado["ficheiros"][-1]
    try:
        alvo = _no_espaco(alvo)
    except Exception as e:  # noqa: BLE001
        alerta("O pcbsim não conseguiu importar o projeto", f"{type(e).__name__}: {e}")
        return 1

    # --- 2. janela de progresso e compilação ----------------------------------
    janela = AppKit.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
        Foundation.NSMakeRect(0, 0, 620, 360),
        AppKit.NSWindowStyleMaskTitled | AppKit.NSWindowStyleMaskMiniaturizable,
        AppKit.NSBackingStoreBuffered,
        False,
    )
    janela.setTitle_(f"pcbsim — {Path(alvo).stem}")
    janela.center()
    vista = janela.contentView()
    rotulo = AppKit.NSTextField.labelWithString_(f"A preparar {Path(alvo).name}: ler a placa e compilar o firmware…")
    rotulo.setFrame_(Foundation.NSMakeRect(20, 318, 580, 22))
    vista.addSubview_(rotulo)
    barra = AppKit.NSProgressIndicator.alloc().initWithFrame_(Foundation.NSMakeRect(20, 294, 580, 16))
    barra.setIndeterminate_(True)
    barra.startAnimation_(None)
    vista.addSubview_(barra)
    rolar = AppKit.NSScrollView.alloc().initWithFrame_(Foundation.NSMakeRect(20, 20, 580, 264))
    rolar.setHasVerticalScroller_(True)
    rolar.setBorderType_(AppKit.NSBezelBorder)
    texto = AppKit.NSTextView.alloc().initWithFrame_(Foundation.NSMakeRect(0, 0, 580, 264))
    texto.setEditable_(False)
    texto.setFont_(AppKit.NSFont.monospacedSystemFontOfSize_weight_(11, 0))
    rolar.setDocumentView_(texto)
    vista.addSubview_(rolar)

    def acrescentar(s: str):
        def _f():
            texto.textStorage().appendAttributedString_(
                Foundation.NSAttributedString.alloc().initWithString_attributes_(s, {AppKit.NSFontAttributeName: texto.font()})
            )
            texto.scrollRangeToVisible_((texto.string().length(), 0))

        AppHelper.callAfter(_f)

    for s in saidas:
        s.ouvinte = acrescentar

    def trabalho():
        try:
            estado["flash"] = compilar(alvo)
        except SystemExit as e:
            estado["erro"] = str(e.code) if e.code not in (None, 0) else None
        except Exception as e:  # noqa: BLE001 — tudo vai para o alerta e para o registo
            traceback.print_exc()
            estado["erro"] = f"{type(e).__name__}: {e}"
        estado["feito"] = True
        # Um stop_ que chegasse depois desta fase parava o ciclo do pywebview e fechava a simulação.
        AppHelper.callAfter(lambda: estado["fase"] == 2 and parar())

    janela.makeKeyAndOrderFront_(None)
    app.activateIgnoringOtherApps_(True)
    estado["fase"] = 2
    threading.Thread(target=trabalho, daemon=True).start()
    while not estado["feito"]:
        app.run()
    estado["fase"] = 3
    for s in saidas:
        s.ouvinte = None
    janela.orderOut_(None)
    if estado["erro"]:
        alerta("O pcbsim não conseguiu preparar a simulação", estado["erro"])
        return 1

    # --- 3. a simulação, com a janela 3D do pywebview --------------------------
    from . import cli

    pedido = ["simular", alvo] + (["--flash", estado["flash"]] if estado["flash"] else [])
    try:
        codigo = cli.main(pedido)
    except SystemExit as e:
        codigo = e.code if isinstance(e.code, int) else 1
        if not isinstance(e.code, int) and e.code:
            alerta("O pcbsim não conseguiu abrir a simulação", str(e.code))
            return 1
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        alerta("O pcbsim parou com um erro", f"{type(e).__name__}: {e}")
        return 1
    if codigo not in (0, None):
        try:
            cauda = "\n".join(REGISTO.read_text(encoding="utf-8").splitlines()[-15:])
        except OSError:
            cauda = ""
        alerta("A simulação terminou com erro", cauda)
    return codigo or 0


if __name__ == "__main__":
    sys.exit(main())
