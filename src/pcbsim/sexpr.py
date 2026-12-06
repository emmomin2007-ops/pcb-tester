"""Leitor mínimo de S-expressions, o formato de texto dos ficheiros KiCad 6+.

Cada lista vira uma lista Python; átomos ficam como str. Strings entre aspas
são devolvidas sem aspas (com os escapes resolvidos).
"""

from __future__ import annotations

from typing import Iterator, Union

SExpr = Union[str, list["SExpr"]]


class SExprError(ValueError):
    pass


def _tokens(text: str) -> Iterator[tuple[str, str]]:
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c in " \t\r\n":
            i += 1
        elif c == "(":
            yield ("(", c)
            i += 1
        elif c == ")":
            yield (")", c)
            i += 1
        elif c == '"':
            i += 1
            buf = []
            while i < n and text[i] != '"':
                if text[i] == "\\" and i + 1 < n:
                    nxt = text[i + 1]
                    buf.append({"n": "\n", "t": "\t", "r": "\r"}.get(nxt, nxt))
                    i += 2
                else:
                    buf.append(text[i])
                    i += 1
            if i >= n:
                raise SExprError("string sem aspas de fecho")
            i += 1
            yield ("s", "".join(buf))
        else:
            j = i
            while j < n and text[j] not in ' \t\r\n()"':
                j += 1
            yield ("a", text[i:j])
            i = j


def parse(text: str) -> SExpr:
    """Lê o primeiro elemento de topo do texto."""
    stack: list[list[SExpr]] = []
    root: SExpr | None = None
    for kind, val in _tokens(text):
        if kind == "(":
            stack.append([])
        elif kind == ")":
            if not stack:
                raise SExprError("parêntese de fecho a mais")
            done = stack.pop()
            if stack:
                stack[-1].append(done)
            else:
                root = done
                break
        else:
            if not stack:
                raise SExprError("átomo fora de uma lista")
            stack[-1].append(val)
    if root is None:
        raise SExprError("S-expression incompleta")
    return root


def ler(path) -> SExpr:
    """Lê e interpreta um ficheiro KiCad; um ficheiro estragado dá um SExprError com o nome."""
    from pathlib import Path

    path = Path(path)
    try:
        texto = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise SExprError(f"{path.name}: não é um ficheiro de texto do KiCad (está estragado?)") from None
    try:
        return parse(texto)
    except SExprError as e:
        raise SExprError(f"{path.name}: {e}; o ficheiro está cortado ou estragado (volta a guardá-lo no KiCad)") from None


# ---- ajudas para navegar na árvore -------------------------------------


def head(node: SExpr) -> str | None:
    return node[0] if isinstance(node, list) and node and isinstance(node[0], str) else None


def children(node: SExpr, name: str) -> list[list]:
    """Filhos diretos cuja cabeça é `name`."""
    if not isinstance(node, list):
        return []
    return [c for c in node[1:] if isinstance(c, list) and c and c[0] == name]


def child(node: SExpr, name: str) -> list | None:
    found = children(node, name)
    return found[0] if found else None


def value(node: SExpr, name: str, default: str | None = None) -> str | None:
    """Primeiro argumento do filho `name`, ex.: (lib_id "Device:R") -> "Device:R"."""
    c = child(node, name)
    if c is None or len(c) < 2 or not isinstance(c[1], str):
        return default
    return c[1]


def properties(node: SExpr) -> dict[str, str]:
    """(property "Reference" "R1" ...) -> {"Reference": "R1"}."""
    out: dict[str, str] = {}
    for p in children(node, "property"):
        if len(p) >= 3 and isinstance(p[1], str) and isinstance(p[2], str):
            out[p[1]] = p[2]
    return out


def has_flag(node: SExpr, flag: str) -> bool:
    """Verdadeiro se `flag` aparece como átomo ou como lista com essa cabeça."""
    if not isinstance(node, list):
        return False
    for c in node[1:]:
        if c == flag:
            return True
        if isinstance(c, list) and c and c[0] == flag:
            return not (len(c) > 1 and c[1] == "no")  # (hide no) = falso
    return False
