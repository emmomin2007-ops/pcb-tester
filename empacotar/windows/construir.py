r"""Constrói o PCBSim para o Windows (x64): a pasta da aplicação e o instalador.

    python empacotar\windows\construir.py [pasta de saída]        (por omissão, dist\)

Faz no Windows o que o `empacotar/mac/construir.sh` faz no macOS. Dentro da aplicação: Python
3.13 (python-build-standalone, via uv), o pcbsim com o pywebview e o PlatformIO, o QEMU da
Espressif com o patch do pcbsim, o arduino-cli, o ngspice como biblioteca (ngspice.dll, com
os modelos XSPICE), a ponte em C do ngspice já compilada e o PCBSim.exe (lancador.c).
Fora da aplicação (descarregados na primeira compilação, como hoje): a toolchain do
PlatformIO (~\.platformio), o core esp32 do arduino-cli, os modelos 3D e o KiCad (opcional).

Precisa de: uv, o GCC do MinGW-w64 (gcc e windres), o Pillow (desenha o ícone), o Inno Setup 6
(ISCC.exe), o QEMU com o patch já compilado (`pcbsim instalar-qemu --compilar`, ou
PCBSIM_QEMU=<qemu-system-xtensa.exe>), o arduino-cli (no PATH, ou PCBSIM_ARDUINO_CLI) e o
ngspice (o do KiCad instalado, ou PCBSIM_NGSPICE_DIR=<pasta com bin\ngspice.dll e lib\ngspice>).
O instalador não tem assinatura digital (não há certificado): o Windows avisa ao abri-lo.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import struct
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

AQUI = Path(__file__).resolve().parent
REPO = AQUI.parents[1]
PY_VERSAO = os.environ.get("PY_VERSAO", "3.13")
WEBVIEW2 = "https://go.microsoft.com/fwlink/p/?LinkId=2124703"  # instalador pequeno do WebView2 (Microsoft)
# O Python da aplicação não pode ver as variáveis nem os pacotes do Python de quem constrói.
LIMPO = {k: v for k, v in os.environ.items() if k.upper() not in ("PYTHONHOME", "PYTHONPATH")}
LIMPO.update(PYTHONNOUSERSITE="1", PIP_DISABLE_PIP_VERSION_CHECK="1", PYTHONUTF8="1")


def falta(texto: str):
    print(texto, file=sys.stderr)
    raise SystemExit(1)


def correr(cmd, **mais) -> None:
    print("   >", " ".join(str(c) for c in cmd)[:260], flush=True)
    subprocess.run([str(c) for c in cmd], check=True, **mais)


def saida_de(cmd, **mais) -> str:
    """O que o programa escreveu (stdout); se falhar, mostra tudo e para."""
    r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, errors="replace", **mais)
    if r.returncode != 0 or not r.stdout.strip():
        falta(f"{' '.join(str(c) for c in cmd)[:200]} falhou (código {r.returncode}):\n{(r.stdout + r.stderr)[-2000:]}")
    return r.stdout.strip()


def programa(nome: str, variavel: str | None = None, *sitios: str) -> Path | None:
    """Um programa: pela variável, no PATH, ou num dos sítios do costume."""
    if variavel and os.environ.get(variavel):
        return Path(os.environ[variavel]) if Path(os.environ[variavel]).is_file() else None
    achado = shutil.which(nome)
    if achado:
        return Path(achado)
    return next((Path(s) for s in sitios if Path(s).is_file()), None)


def versao() -> str:
    return re.search(r'^version = "(.*)"', (REPO / "pyproject.toml").read_text(encoding="utf-8"), re.M).group(1)


# --- as DLL de que um programa precisa ------------------------------------------------------------


def importa(ficheiro: Path) -> list[str]:
    """Os nomes das DLL que um .exe ou .dll importa (tabelas de importação, normal e adiada)."""
    dados = Path(ficheiro).read_bytes()
    pe = struct.unpack_from("<I", dados, 0x3C)[0]
    if dados[pe:pe + 4] != b"PE\0\0":
        return []
    n_seccoes, tam_opcional = struct.unpack_from("<H", dados, pe + 6)[0], struct.unpack_from("<H", dados, pe + 20)[0]
    opcional = pe + 24
    diretorios = opcional + (112 if struct.unpack_from("<H", dados, opcional)[0] == 0x20B else 96)
    seccoes = []
    for i in range(n_seccoes):
        tamanho_virtual, rva, tamanho, posicao = struct.unpack_from("<IIII", dados, opcional + tam_opcional + 40 * i + 8)
        seccoes.append((rva, max(tamanho_virtual, tamanho), posicao))

    def onde(rva: int) -> int | None:
        return next((posicao + rva - inicio for inicio, tamanho, posicao in seccoes if inicio <= rva < inicio + tamanho), None)

    nomes = []
    for indice, tamanho_entrada, campo_nome in ((1, 20, 12), (13, 32, 4)):  # importação normal; adiada
        rva = struct.unpack_from("<I", dados, diretorios + 8 * indice)[0]
        p = onde(rva) if rva else None
        while p is not None and any(dados[p:p + tamanho_entrada]):
            n = onde(struct.unpack_from("<I", dados, p + campo_nome)[0])
            if n is not None:
                nomes.append(dados[n:dados.index(b"\0", n)].decode("ascii", "replace"))
            p += tamanho_entrada
    return nomes


def fecho(ficheiro: Path, pasta: Path) -> list[Path]:
    """As DLL da `pasta` de que o ficheiro precisa, direta ou indiretamente (as do Windows não contam)."""
    disponiveis = {p.name.lower(): p for p in Path(pasta).glob("*.dll")}
    vistas: dict[str, Path] = {}
    fila = [Path(ficheiro)]
    while fila:
        for nome in importa(fila.pop()):
            chave = nome.lower()
            if chave in vistas or chave == "ucrtbase.dll" or chave.startswith(("api-ms-", "ext-ms-")):
                continue
            if chave in disponiveis:
                vistas[chave] = disponiveis[chave]
                fila.append(disponiveis[chave])
    return sorted(vistas.values())


# --- os passos --------------------------------------------------------------------------------------


def python_do_uv(uv: Path, obra: Path) -> Path:
    """A pasta de um Python completo e que se pode mudar de sítio (python-build-standalone)."""
    amb = {**LIMPO, "UV_PYTHON_INSTALL_DIR": str(obra / "uv")}
    try:
        correr([uv, "python", "install", "--no-bin", PY_VERSAO], env=amb)
    except subprocess.CalledProcessError:  # um uv mais antigo não tem o --no-bin
        correr([uv, "python", "install", PY_VERSAO], env=amb)
    r = subprocess.run([str(uv), "python", "find", "--system", "--managed-python", PY_VERSAO], env=amb, capture_output=True, text=True)
    achados = [Path(r.stdout.strip().splitlines()[-1])] if r.returncode == 0 and r.stdout.strip() else []
    achados += sorted((obra / "uv").glob(f"cpython-{PY_VERSAO}*/python.exe"), reverse=True)  # se o `find` não o disser
    if not achados:
        falta(f"O uv não instalou o Python {PY_VERSAO} em {obra / 'uv'}:\n{r.stdout}{r.stderr}")
    casa = achados[0].resolve().parent
    if (casa / "pyvenv.cfg").exists():
        falta(f"O Python encontrado ({casa}) é um venv e não o Python do uv: sai do venv e tenta outra vez.")
    if not any(p.name.lower() != "python3.dll" for p in casa.glob("python3*.dll")):
        falta(f"Falta a python3XX.dll em {casa}: não é o Python do uv (python-build-standalone).")
    return casa


def por_python(casa: Path, app: Path) -> Path:
    destino = app / "python"
    shutil.copytree(casa, destino)
    (destino / "Lib" / "EXTERNALLY-MANAGED").unlink(missing_ok=True)
    # o tkinter não se usa; os cabeçalhos e as .lib só servem para compilar módulos
    for pasta in ("tcl", "Lib/tkinter", "Lib/idlelib", "Lib/test", "Lib/turtledemo", "include", "libs"):
        shutil.rmtree(destino / pasta, ignore_errors=True)
    for padrao in ("DLLs/_tkinter*", "DLLs/tcl*.dll", "DLLs/tk*.dll", "tcl*.dll", "tk*.dll"):
        for f in destino.glob(padrao):
            f.unlink()
    return destino / "python.exe"


def por_pcbsim(py: Path, gcc: Path) -> None:
    subprocess.run([str(py), "-m", "ensurepip", "--upgrade"], env=LIMPO, stdout=subprocess.DEVNULL, check=False)
    correr([py, "-m", "pip", "install", "-q", "--no-warn-script-location", "--upgrade", "pip"], env=LIMPO)
    correr([py, "-m", "pip", "install", "-q", "--no-warn-script-location", f"{REPO}[firmware]"], env=LIMPO)
    # Os programas que o pip põe em Scripts têm lá dentro o caminho deste Python nesta máquina: noutro
    # PC não arrancam. O pio da aplicação é o ferramentas\bin\pio.exe.
    for f in (py.parent / "Scripts").glob("*.exe"):
        f.unlink()
    # Ponte em C da co-simulação com o ngspice: já compilada dentro da aplicação, para não ser preciso
    # um compilador no PC de quem a usa (é o próprio pcbsim que a compila, como no primeiro uso).
    codigo = ("from pathlib import Path; from pcbsim import ponte; "
              "print(ponte.compilar(Path(ponte.__file__).with_name('_ponte_spice' + ponte.EXT)))")
    correr([py, "-c", codigo], env={**LIMPO, "CC": str(gcc)})
    # Tudo compilado para .pyc agora: a aplicação não escreve na sua pasta (PYTHONDONTWRITEBYTECODE).
    # -f e unchecked-hash: os .pyc valem sempre, mesmo que a data dos ficheiros mude ao instalar
    # (os que o pip deixa valem só enquanto a data do .py for a mesma).
    subprocess.run([str(py), "-m", "compileall", "-q", "-f", "-j", "0", "--invalidation-mode", "unchecked-hash", str(py.parent / "Lib")],
                   env=LIMPO, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)


def por_executaveis(app: Path, obra: Path, gcc: Path, v: str) -> Path:
    """O PCBSim.exe (com o ícone e a versão) e o pio.exe. Devolve o .ico."""
    windres = gcc.with_name("windres.exe")
    if not windres.is_file():
        falta(f"Falta o windres ao lado do gcc ({gcc.parent}).")
    numeros = (re.findall(r"\d+", v) + ["0"] * 4)[:4]
    ico = obra / "PCBSim.ico"
    correr([sys.executable, AQUI / "icone.py", ico])
    (obra / "PCBSim.manifest").write_text(
        (AQUI / "PCBSim.manifest").read_text(encoding="utf-8").replace("@VERSAO4@", ".".join(numeros)), encoding="utf-8")
    (obra / "PCBSim.rc").write_text(
        (AQUI / "PCBSim.rc").read_text(encoding="utf-8").replace("@VERSAO_VIRGULAS@", ",".join(numeros)).replace("@VERSAO@", v),
        encoding="utf-8")
    correr([windres, "--codepage=65001", "PCBSim.rc", "-O", "coff", "-o", "PCBSim.res.o"], cwd=obra)
    # -static: os dois programas só dependem do Windows.
    correr([gcc, "-O2", "-Wall", "-municode", "-mwindows", "-static", "-o", app / "PCBSim.exe", AQUI / "lancador.c",
            obra / "PCBSim.res.o", "-lshell32"])
    (app / "ferramentas" / "bin").mkdir(parents=True, exist_ok=True)
    correr([gcc, "-O2", "-Wall", "-municode", "-static", "-o", app / "ferramentas" / "bin" / "pio.exe", AQUI / "pio.c"])
    shutil.copy2(app / "ferramentas" / "bin" / "pio.exe", app / "ferramentas" / "bin" / "platformio.exe")
    return ico


def por_qemu(qemu: Path, app: Path) -> None:
    origem, destino = qemu.parent.parent, app / "ferramentas" / "qemu"
    (destino / "bin").mkdir(parents=True)
    for f in [qemu, *qemu.parent.glob("*.dll")]:
        shutil.copy2(f, destino / "bin" / f.name)
    (destino / "share" / "qemu").mkdir(parents=True)
    roms = list((origem / "share" / "qemu").glob("esp*.bin"))
    if not roms:
        falta(f"Faltam as ROM dos chips (esp*.bin) em {origem / 'share' / 'qemu'}.")
    for f in roms:
        shutil.copy2(f, destino / "share" / "qemu" / f.name)
    # Marca do patch: a aplicação avisa se o QEMU que traz não corresponde ao patch do código.
    atual = hashlib.sha256((REPO / "src" / "pcbsim" / "qemu_patches" / "entradas-gpio.patch").read_bytes()).hexdigest()
    marca = origem / "share" / "pcbsim-patch.sha256"
    if not marca.is_file() or marca.read_text(encoding="utf-8").strip() != atual:
        print(f"Aviso: o QEMU em {origem} não foi compilado com o patch atual; corre 'pcbsim instalar-qemu --compilar' antes de empacotar.")
    if marca.is_file():
        shutil.copy2(marca, destino / "share" / marca.name)


def pasta_do_ngspice() -> tuple[Path, Path] | None:
    """(ngspice.dll, pasta dos modelos XSPICE): de PCBSIM_NGSPICE_DIR ou do KiCad mais novo instalado."""
    pastas = [Path(os.environ["PCBSIM_NGSPICE_DIR"])] if os.environ.get("PCBSIM_NGSPICE_DIR") else []
    for raiz in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"),
                 str(Path(os.environ.get("LOCALAPPDATA", "")) / "Programs")):
        if raiz and (Path(raiz) / "KiCad").is_dir():
            versoes = [p for p in (Path(raiz) / "KiCad").iterdir() if p.is_dir()]
            pastas += sorted(versoes, key=lambda p: [int(n) for n in re.findall(r"\d+", p.name)], reverse=True)
    for pasta in pastas:
        for dll in (pasta / "bin" / "ngspice.dll", pasta / "dll-vs" / "ngspice.dll"):
            if dll.is_file() and any((pasta / "lib" / "ngspice").glob("*.cm")):
                return dll, pasta / "lib" / "ngspice"
    return None


def por_ngspice(dll: Path, modelos: Path, app: Path, py: Path) -> None:
    ng = app / "ferramentas" / "ngspice"
    (ng / "bin").mkdir(parents=True)
    (ng / "lib" / "ngspice").mkdir(parents=True)
    (ng / "share" / "ngspice" / "scripts").mkdir(parents=True)
    for f in [dll, *fecho(dll, dll.parent)]:
        shutil.copy2(f, ng / "bin" / f.name)
    # Modelos de código do XSPICE (*.cm): o pcbsim carrega-os com `codemodel` (spice.py).
    for cm in modelos.glob("*.cm"):
        shutil.copy2(cm, ng / "lib" / "ngspice" / cm.name)
        for f in fecho(cm, dll.parent):
            shutil.copy2(f, ng / "bin" / f.name)
    (ng / "share" / "ngspice" / "scripts" / "spinit").write_text(
        "* spinit do PCBSim: os modelos XSPICE carregam-se no arranque (src/pcbsim/spice.py)\nset ngbehavior=kicad\n", encoding="utf-8")
    amb = {**LIMPO, "PCBSIM_NGSPICE": str(ng / "bin" / "ngspice.dll"), "PCBSIM_NGSPICE_CM": str(ng / "lib" / "ngspice"),
           "SPICE_SCRIPTS": str(ng / "share" / "ngspice" / "scripts")}
    codigo = ("from pcbsim import spice; s = spice.Ngspice.carregar(); r = s.correr('t\\nV1 a 0 1\\nR1 a 0 1k', 'op'); "
              "print('ngspice', s.versao, 'ok:', r['v(a)'], '|', len(s.codemodels), 'modelos XSPICE')")
    correr([py, "-c", codigo], env=amb)


def verificar(app: Path, obra: Path) -> None:
    """O que foi construído arranca, só com o que está dentro da pasta da aplicação."""
    amb = {k: v for k, v in LIMPO.items() if not k.upper().startswith("PCBSIM_")}
    ferramentas = app / "ferramentas"
    print(saida_de([ferramentas / "qemu" / "bin" / "qemu-system-xtensa.exe", "--version"], env=amb).splitlines()[0])
    print(saida_de([ferramentas / "bin" / "arduino-cli.exe", "version"], env=amb).splitlines()[0])
    print(saida_de([ferramentas / "bin" / "pio.exe", "--version"], env=amb).splitlines()[-1])
    # O PCBSim.exe com uma opção do Python porta-se como o pythonw: diz o que tem lá dentro.
    relato = obra / "pcbsim-exe.txt"
    relato.unlink(missing_ok=True)
    codigo = ("import sys, pcbsim, webview, numpy, pypdf, platformio; from pcbsim import ponte, app_win; "
              "lib = ponte.carregar(); "
              f"open(r'{relato}', 'w', encoding='utf-8').write('\\n'.join(["
              "'executavel: ' + sys.executable, 'python: ' + sys.version.split()[0], 'pcbsim: ' + pcbsim.__version__, "
              "'recursos: ' + str(app_win.recursos()), 'ponte: ' + (lib._name if lib is not None else 'NAO CARREGOU: ' + ponte.erro)]))")
    correr([app / "PCBSim.exe", "-c", codigo], env=amb)
    texto = relato.read_text(encoding="utf-8")
    print(texto)
    recursos = next((linha[len("recursos: "):] for linha in texto.splitlines() if linha.startswith("recursos: ")), "")
    if os.path.normcase(recursos) != os.path.normcase(str(app)) or "_ponte_spice.dll" not in texto or "NAO CARREGOU" in texto:
        falta("O PCBSim.exe construído não está como devia (ver acima).")


def por_instalador(iscc: Path, app: Path, saida: Path, obra: Path, ico: Path, v: str) -> Path:
    webview2 = Path(os.environ.get("PCBSIM_WEBVIEW2_SETUP") or obra / "MicrosoftEdgeWebview2Setup.exe")
    if not webview2.is_file():
        print(f"   a descarregar o instalador do WebView2 ({WEBVIEW2})")
        for tentativa in range(3):
            try:
                with urllib.request.urlopen(WEBVIEW2, timeout=120) as r:
                    webview2.write_bytes(r.read())
                break
            except OSError:
                if tentativa == 2:
                    raise
                time.sleep(5)
    if webview2.stat().st_size < 500_000 or webview2.read_bytes()[:2] != b"MZ":
        falta(f"{webview2} não parece o instalador do WebView2.")
    numeros = (re.findall(r"\d+", v) + ["0"] * 4)[:4]
    correr([iscc, "/Qp", f"/DVersao={v}", f"/DVersao4={'.'.join(numeros)}", f"/DPasta={app}", f"/DSaida={saida}",
            f"/DWebView2={webview2}", f"/DIcone={ico}", AQUI / "PCBSim.iss"])
    return saida / f"PCBSim-{v}-setup.exe"


def tamanho(caminho: Path) -> str:
    ficheiros = [caminho] if caminho.is_file() else [f for f in caminho.rglob("*") if f.is_file()]
    return f"{sum(f.stat().st_size for f in ficheiros) / 1e6:.0f} MB"


def main() -> None:
    if os.name != "nt":
        falta("O construir.py é para o Windows (no macOS: empacotar/mac/construir.sh).")
    saida = Path(sys.argv[1] if len(sys.argv) > 1 else REPO / "dist").resolve()
    saida.mkdir(parents=True, exist_ok=True)
    obra, app = saida / ".obra", saida / "PCBSim"
    v = versao()

    uv = programa("uv") or falta("Falta o uv: pip install uv (ou https://docs.astral.sh/uv/).")
    gcc = programa("gcc", "CC", r"C:\mingw64\bin\gcc.exe", r"C:\msys64\mingw64\bin\gcc.exe", r"C:\msys64\ucrt64\bin\gcc.exe") \
        or falta("Falta o GCC do MinGW-w64 (gcc e windres), no PATH ou em CC.")
    iscc = programa("ISCC", "PCBSIM_ISCC", r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe", r"C:\Program Files\Inno Setup 6\ISCC.exe",
                    str(Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 6" / "ISCC.exe")) \
        or falta("Falta o Inno Setup 6 (ISCC.exe): https://jrsoftware.org/isdl.php (ou PCBSIM_ISCC=<ISCC.exe>).")
    qemu = programa("", "PCBSIM_QEMU", str(Path.home() / ".pcbsim" / "qemu-pcbsim" / "bin" / "qemu-system-xtensa.exe")) \
        or falta("Falta o QEMU com o patch: corre 'pcbsim instalar-qemu --compilar' (ou PCBSIM_QEMU=<qemu-system-xtensa.exe>).")
    arduino = programa("arduino-cli", "PCBSIM_ARDUINO_CLI") \
        or falta("Falta o arduino-cli (https://arduino.github.io/arduino-cli/), no PATH ou em PCBSIM_ARDUINO_CLI.")
    ngspice = pasta_do_ngspice() \
        or falta("Falta o ngspice: instala o KiCad (traz o ngspice.dll) ou define PCBSIM_NGSPICE_DIR=<pasta com bin\\ngspice.dll e lib\\ngspice>.")
    try:
        import PIL  # noqa: F401
    except ImportError:
        falta("Falta o Pillow (desenha o ícone): pip install pillow.")

    shutil.rmtree(app, ignore_errors=True)
    obra.mkdir(parents=True, exist_ok=True)
    print(f"== Python {PY_VERSAO}", flush=True)
    py = por_python(python_do_uv(uv, obra), app)
    print("== pcbsim e dependências", flush=True)
    por_pcbsim(py, gcc)
    print("== executáveis", flush=True)
    ico = por_executaveis(app, obra, gcc, v)
    print("== QEMU com o patch", flush=True)
    por_qemu(qemu, app)
    print("== ngspice (ngspice.dll)", flush=True)
    por_ngspice(*ngspice, app, py)
    print("== arduino-cli", flush=True)
    shutil.copy2(arduino, app / "ferramentas" / "bin" / "arduino-cli.exe")
    print("== licenças e LEIA-ME", flush=True)
    shutil.copy2(REPO / "LICENSE", app / "LICENSE.txt")
    for nome in ("LEIA-ME.txt", "TERCEIROS.txt"):
        (app / nome).write_text((AQUI / nome).read_text(encoding="utf-8").replace("@VERSAO@", v), encoding="utf-8")
    print("== verificação", flush=True)
    verificar(app, obra)
    print("== instalador", flush=True)
    instalador = por_instalador(iscc, app, saida, obra, ico, v)
    print(f"{app}: {tamanho(app)}\n{instalador}: {tamanho(instalador)}")
    print(f"Pronto: {app} e {instalador}")


if __name__ == "__main__":
    main()
