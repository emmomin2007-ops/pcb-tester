"""Copia as bibliotecas do Homebrew de que um executável precisa para ao pé dele.

    python relocar_dylibs.py <executável> <pasta lib>
    python relocar_dylibs.py <pasta lib>/libX.dylib <pasta lib>   (uma biblioteca, ex.: a libngspice)

Fica <executável> -> @executable_path/../lib/X e cada lib -> @loader_path/X, para o
QEMU compilado com o Homebrew correr num Mac sem o Homebrew. Assinatura ad hoc no fim
(sem conta de programador; no arm64 sem assinatura nem arranca).
"""

import shutil
import subprocess
import sys
from pathlib import Path

SISTEMA = ("/usr/lib/", "/System/")
PROCURAR = [Path("/opt/homebrew/lib"), Path("/usr/local/lib")]


def dependencias(f: Path) -> list[str]:
    linhas = subprocess.run(["otool", "-L", str(f)], capture_output=True, text=True, check=True).stdout.splitlines()[1:]
    return [l.strip().split(" (")[0] for l in linhas if l.strip()]


def resolver(dep: str, origem: Path) -> Path:
    if dep.startswith("@rpath/") or dep.startswith("@loader_path/"):
        nome = dep.split("/", 1)[1]
        for d in [origem.parent, *PROCURAR]:
            if (d / nome).exists():
                return (d / nome).resolve()
        raise SystemExit(f"não encontro {dep} (pedido por {origem})")
    return Path(dep).resolve()


def main() -> None:
    exe, lib = Path(sys.argv[1]), Path(sys.argv[2])
    lib.mkdir(parents=True, exist_ok=True)
    e_biblioteca = exe.suffix in (".dylib", ".cm", ".so")  # carregada pelo Python (ctypes): as dependências ficam ao lado dela
    if e_biblioteca:
        subprocess.run(["install_name_tool", "-id", f"@loader_path/{exe.name}", str(exe)], check=True, capture_output=True)
    origem_de: dict[Path, Path] = {}  # cópia -> original (para resolver @rpath)
    fila = [(exe, exe.resolve())]
    feitos = set()
    while fila:
        f, orig = fila.pop()
        if f in feitos:
            continue
        feitos.add(f)
        prefixo = "@executable_path/../lib/" if f == exe and not e_biblioteca else "@loader_path/"
        for dep in dependencias(f):
            if dep.startswith(SISTEMA) or dep.startswith("@executable_path"):
                continue
            if (f != exe or e_biblioteca) and Path(dep).name == f.name:  # o próprio id
                continue
            real = resolver(dep, orig)
            copia = lib / Path(dep).name
            if not copia.exists():
                shutil.copy2(real, copia)
                copia.chmod(0o755)
                subprocess.run(["install_name_tool", "-id", f"@loader_path/{copia.name}", str(copia)], check=True, capture_output=True)
                fila.append((copia, real))
            subprocess.run(["install_name_tool", "-change", dep, prefixo + copia.name, str(f)], check=True, capture_output=True)
    for f in feitos:
        subprocess.run(["codesign", "--force", "-s", "-", str(f)], check=True, capture_output=True)
    for f in sorted(feitos):
        resto = [d for d in dependencias(f) if not d.startswith(SISTEMA) and not d.startswith("@")]
        if resto:
            raise SystemExit(f"{f} ainda aponta para {resto}")
    print(f"{len(feitos) - 1} bibliotecas copiadas para {lib}")


if __name__ == "__main__":
    main()
