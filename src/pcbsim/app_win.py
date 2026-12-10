"""Arranque do pcbsim como aplicação do Windows (PCBSim.exe), sem consola.

    PCBSim/PCBSim.exe                 executável (carrega o Python que vem na pasta; empacotar/windows/lancador.c)
    PCBSim/python/                    Python com o pcbsim e as dependências
    PCBSim/ferramentas/               QEMU com o patch, arduino-cli, pio, ngspice (ngspice.dll)

Faz no Windows o que o app_mac.py faz no macOS, por esta ordem:

1. recebe o .pcb_sim do Explorador (duplo clique, "Abrir com" ou arrastar para o ícone);
   uma pasta do KiCad sem .pcb_sim é primeiro importada para o espaço de trabalho;
2. se o pcbsim já está aberto, entrega-lhe o ficheiro e sai: há uma só janela, e um
   .pcb_sim aberto no Explorador com a janela aberta abre-se nela, no Preparar (no macOS
   é o sistema que faz isto; aqui é um pipe com nome, um por utilizador);
3. abre a janela única (janela.py): no Preparar desse projeto ou, aberta sem ficheiro,
   no Início;
4. um erro aparece numa caixa de mensagem ou na janela, e tudo o que o pcbsim escreve
   fica em %LOCALAPPDATA%/pcbsim/Logs/pcbsim.log.

Também corre fora da app (`python -m pcbsim.app_win [ficheiro]`), com as ferramentas
que o pcbsim encontra sozinho.
"""

from __future__ import annotations

import os
import re
import sys
import threading
import time
import traceback
from pathlib import Path

from . import plataforma
from .app_mac import _no_espaco, _Saida

REGISTO = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "pcbsim" / "Logs" / "pcbsim.log"
ID_DA_APP = "pcbsim.PCBSim"  # o Windows junta as janelas e o ícone da barra de tarefas por este nome
WEBVIEW2 = "https://go.microsoft.com/fwlink/p/?LinkId=2124703"  # instalador do WebView2 (Microsoft)


def recursos() -> Path | None:
    """A pasta da aplicação instalada (a que tem `python` e `ferramentas`), quando se corre de dentro dela."""
    exe = Path(sys.executable).resolve()
    for pasta in (exe.parent, exe.parent.parent):
        if (pasta / "ferramentas").is_dir() and (pasta / "python").is_dir():
            return pasta
    return None


def preparar_ambiente() -> None:
    """Ferramentas da aplicação nas variáveis do pcbsim (como o app_mac faz com as do .app)."""
    os.environ.pop("PYTHONHOME", None)  # do lançador; não passar a outros Pythons (toolchains)
    res = recursos()
    if res is None:
        return
    f = res / "ferramentas"
    for var, caminho in (
        ("PCBSIM_QEMU", f / "qemu" / "bin" / "qemu-system-xtensa.exe"),
        ("PCBSIM_PIO", f / "bin" / "pio.exe"),
        ("PCBSIM_ARDUINO_CLI", f / "bin" / "arduino-cli.exe"),
        ("PCBSIM_NGSPICE", f / "ngspice" / "bin" / "ngspice.dll"),
        ("PCBSIM_NGSPICE_CM", f / "ngspice" / "lib" / "ngspice"),
        ("SPICE_SCRIPTS", f / "ngspice" / "share" / "ngspice" / "scripts"),
        ("PCBSIM_RENODE", f / "renode" / "Renode.exe"),
    ):
        if caminho.exists() and not os.environ.get(var):
            os.environ[var] = str(caminho)
    atual = os.environ.get("PATH", "").split(os.pathsep)
    extra = [str(f / "bin")]
    os.environ["PATH"] = os.pathsep.join(extra + [p for p in atual if p and p not in extra])


def _redirecionar() -> None:
    """stdout/stderr para o ficheiro de registo (e para a consola, se houver uma)."""
    REGISTO.parent.mkdir(parents=True, exist_ok=True)
    f = open(REGISTO, "a", encoding="utf-8", buffering=1)
    f.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} · pcbsim {sys.argv[1:]} =====\n")
    tty = sys.stdout is not None and sys.stdout.isatty()
    sys.stdout, sys.stderr = _Saida(f, sys.stdout if tty else None), _Saida(f, sys.stderr if tty else None)


# --- caixas de mensagem ------------------------------------------------------------------------


def _caixa(titulo: str, texto: str, pergunta: bool = False) -> bool:
    """Caixa de mensagem do Windows. Com `pergunta`, tem Sim e Não e devolve True no Sim."""
    import ctypes

    MB_OK, MB_YESNO, MB_ICONERROR, MB_SETFOREGROUND, IDYES = 0x0, 0x4, 0x10, 0x10000, 6
    estilo = (MB_YESNO if pergunta else MB_OK) | MB_ICONERROR | MB_SETFOREGROUND
    try:
        return ctypes.windll.user32.MessageBoxW(None, texto[-3000:], titulo, estilo) == IDYES
    except (AttributeError, OSError):
        return False


def alerta(titulo: str, texto: str) -> None:
    """Um erro que a janela não pode mostrar; pergunta se é para abrir o registo (no macOS, "Ver o registo")."""
    if _caixa(titulo, f"{texto[-2500:]}\n\nAbrir o registo do pcbsim ({REGISTO})?", pergunta=True):
        try:
            os.startfile(REGISTO)  # noqa: S606 — o ficheiro de registo do próprio pcbsim
        except OSError:
            pass


# --- uma só janela -----------------------------------------------------------------------------


def _canal() -> str:
    """Nome do pipe por onde uma segunda cópia entrega o ficheiro à que já está aberta (um por utilizador)."""
    import getpass

    try:
        utilizador = getpass.getuser()
    except (OSError, KeyError):
        utilizador = "utilizador"
    return rf"\\.\pipe\pcbsim-app-{re.sub(r'[^A-Za-z0-9_.-]', '_', utilizador)}"


def entregar(alvo: str | None, canal: str | None = None) -> bool:
    """Entrega `alvo` (ou só "vem para a frente") ao pcbsim que já está aberto. False se não há nenhum."""
    from multiprocessing.connection import Client

    try:
        import ctypes

        ctypes.windll.user32.AllowSetForegroundWindow(-1)  # a outra cópia pode pôr a sua janela à frente
    except (AttributeError, OSError):
        pass
    try:
        with Client(canal or _canal(), family="AF_PIPE") as c:
            c.send_bytes((alvo or "").encode("utf-8"))
        return True
    except OSError:
        return False


def escutar(ao_receber, canal: str | None = None):
    """Fica a receber os ficheiros das cópias que se abrirem a seguir; chama `ao_receber(caminho)` por cada
    uma ("" se foi aberta sem ficheiro). Devolve o que se fecha no fim, ou None se já há outra cópia a escutar."""
    from multiprocessing.connection import Listener

    try:
        escuta = Listener(canal or _canal(), family="AF_PIPE")
    except OSError:  # o pipe já existe: há outra cópia aberta
        return None

    def ciclo():
        while True:
            try:
                ligacao = escuta.accept()
            except (OSError, EOFError):
                return  # fechado no fim
            try:
                with ligacao:
                    alvo = ligacao.recv_bytes(65536).decode("utf-8", "replace")
            except (OSError, EOFError, ValueError):
                continue
            try:
                ao_receber(alvo)
            except Exception:  # noqa: BLE001 — um pedido estranho não pode parar a escuta
                traceback.print_exc()

    threading.Thread(target=ciclo, daemon=True, name="pcbsim-uma-janela").start()
    return escuta


def _janela_do_processo() -> int:
    """A janela principal deste processo (0 se ainda não há)."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    achadas: list[int] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def ver(hwnd, _):
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == os.getpid() and user32.IsWindowVisible(hwnd) and user32.GetWindowTextLengthW(hwnd) and not user32.GetWindow(hwnd, 4):
            achadas.append(hwnd)  # 4 = GW_OWNER: só janelas sem dona (não os diálogos)
        return True

    user32.EnumWindows(ver, 0)
    return achadas[0] if achadas else 0


def para_a_frente() -> None:
    """Traz a janela do pcbsim para a frente (e tira-a de minimizada)."""
    try:
        import ctypes

        user32 = ctypes.windll.user32
        hwnd = _janela_do_processo()
        if hwnd:
            if user32.IsIconic(hwnd):
                user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            user32.SetForegroundWindow(hwnd)
    except (AttributeError, OSError):
        pass


def _abrir_na_janela(alvo: str) -> None:
    """Um .pcb_sim aberto no Explorador com a janela aberta abre-se nela, no Preparar."""
    from . import inicio, janela

    para_a_frente()
    api = janela.api_atual
    if not alvo or api is None or api._win is None:
        return

    def trabalho():  # ler a placa demora: fora do fio que escuta
        try:
            api._abrir_ficheiro(_no_espaco(alvo))
        except Exception as e:  # noqa: BLE001 — aparece na janela e no registo
            traceback.print_exc()
            api._mostrar_erro(inicio._mensagem(e))

    threading.Thread(target=trabalho, daemon=True).start()


# --- arranque ----------------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    alvo = next((a for a in reversed(argv) if not a.startswith("-")), None)
    if alvo is not None:
        alvo = str(Path(alvo).expanduser().resolve())
    # --- 1. já há um pcbsim aberto? entrega-se o ficheiro e sai-se -----------
    escuta = escutar(_abrir_na_janela)
    if escuta is None:
        if entregar(alvo):
            return 0
        escuta = escutar(_abrir_na_janela)  # a outra cópia fechou entretanto
    preparar_ambiente()
    _redirecionar()
    plataforma.sem_janelas_de_consola()
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(ID_DA_APP)
    except (AttributeError, OSError):
        pass
    try:
        if not plataforma.tem_webview2():
            print("Falta o WebView2 da Microsoft: a janela não abre.")
            if _caixa("O pcbsim precisa do WebView2",
                      "A janela do pcbsim usa o WebView2 da Microsoft (o motor do Edge), que não está instalado neste "
                      "Windows.\n\nAbrir a página da Microsoft para o instalar?", pergunta=True):
                import webbrowser

                webbrowser.open(WEBVIEW2)
            return 1
        if alvo is not None:
            try:
                alvo = _no_espaco(alvo)
            except Exception as e:  # noqa: BLE001
                traceback.print_exc()
                alerta("O pcbsim não conseguiu importar o projeto", f"{type(e).__name__}: {e}")
                alvo = None

        # --- 2. a janela única (Início, Preparar, Simular) -----------------------
        from . import janela

        try:
            return janela.main(alvo, inicio_se_falhar=True) or 0
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            alerta("O pcbsim parou com um erro", f"{type(e).__name__}: {e}")
            return 1
    finally:
        if escuta is not None:
            escuta.close()


if __name__ == "__main__":
    sys.exit(main())
