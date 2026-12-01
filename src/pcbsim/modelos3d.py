"""Modelos 3D dos componentes, os mesmos que o KiCad usa.

O footprint diz qual é o modelo (ex.: `${KICAD8_3DMODEL_DIR}/Resistor_SMD.3dshapes/
R_0805_2012Metric.wrl`). Procura-se por esta ordem:

1. no projeto (`${KIPRJMOD}`) ou numa variável de ambiente com o mesmo nome;
2. na instalação do KiCad (macOS, Linux);
3. na cache do pcbsim (`~/.pcbsim/modelos3d`);
4. na biblioteca oficial do KiCad (só STEP), que é descarregada e fica na cache.

Se o .wrl não existir, tenta-se o .step com o mesmo nome (e o contrário).
"""

from __future__ import annotations

import os
import re
import threading
import urllib.error
import urllib.request
from pathlib import Path

OFICIAL = "https://gitlab.com/kicad/libraries/kicad-packages3D/-/raw/master/"
CACHE = Path.home() / ".pcbsim" / "modelos3d"

SISTEMA = [
    Path("/Applications/KiCad/KiCad.app/Contents/SharedSupport/3dmodels"),
    Path.home() / "Library/Application Support/kicad/3dmodels",
    Path("/usr/share/kicad/3dmodels"),
    Path("/usr/local/share/kicad/3dmodels"),
    Path("/usr/share/kicad-packages3D"),
]

_VAR = re.compile(r"^\$\{([A-Z0-9_]+)\}[/\\]?(.*)$")
_lock = threading.Lock()
_falhou: set[str] = set()


def _alternativas(rel: str) -> list[str]:
    base, ext = os.path.splitext(rel)
    exts = [ext] + [e for e in (".step", ".stp", ".wrl") if e != ext.lower()]
    return [base + e for e in exts]


def _sistema_dirs(var: str) -> list[Path]:
    dirs = []
    for name in (var, "KICAD9_3DMODEL_DIR", "KICAD8_3DMODEL_DIR", "KICAD7_3DMODEL_DIR", "KICAD6_3DMODEL_DIR", "KISYS3DMOD"):
        v = os.environ.get(name)
        if v:
            dirs.append(Path(v))
    return dirs + SISTEMA


def resolve(ficheiro: str, projeto: Path) -> tuple[Path | None, str | None]:
    """Ficheiro local do modelo (ou None) e o caminho relativo na biblioteca oficial (ou None)."""
    ficheiro = ficheiro.replace("\\", "/")
    if os.path.splitext(ficheiro)[1].lower() not in (".step", ".stp", ".wrl"):
        return None, None  # só modelos 3D, nunca outro ficheiro qualquer
    m = _VAR.match(ficheiro)
    if m:
        var, rel = m.groups()
        if var == "KIPRJMOD":
            dirs = [projeto]
            oficial = None
        else:
            dirs = _sistema_dirs(var)
            oficial = rel if ".3dshapes/" in rel else None
    elif os.path.isabs(ficheiro):
        dirs, rel, oficial = [Path("/")], ficheiro.lstrip("/"), None
    else:
        dirs, rel, oficial = [projeto], ficheiro, None
    for d in dirs:
        for alt in _alternativas(rel):
            p = d / alt
            if p.is_file():
                return p, oficial
    if oficial:
        for alt in _alternativas(oficial):
            p = CACHE / alt
            if p.is_file():
                return p, oficial
    return None, oficial


def obter(ficheiro: str, projeto: Path, descarregar: bool = True) -> tuple[bytes, str] | None:
    """Conteúdo do modelo e o formato ("step" ou "wrl"); None se não houver."""
    local, oficial = resolve(ficheiro, projeto)
    if local is None and oficial and descarregar:
        local = _descarregar(oficial)
    if local is None:
        return None
    fmt = "wrl" if local.suffix.lower() == ".wrl" else "step"
    return local.read_bytes(), fmt


def _descarregar(rel: str) -> Path | None:
    step = os.path.splitext(rel)[0] + ".step"  # a biblioteca oficial atual só tem STEP
    with _lock:
        if step in _falhou:
            return None
    destino = CACHE / step
    url = OFICIAL + urllib.request.quote(step)
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "pcbsim"}), timeout=30) as r:
            data = r.read()
    except (urllib.error.URLError, TimeoutError, OSError):
        with _lock:
            _falhou.add(step)
        return None
    if not data.lstrip().startswith(b"ISO-10303"):
        with _lock:
            _falhou.add(step)
        return None
    destino.parent.mkdir(parents=True, exist_ok=True)
    tmp = destino.with_suffix(".parcial")
    tmp.write_bytes(data)
    tmp.replace(destino)
    return destino
