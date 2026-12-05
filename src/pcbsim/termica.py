"""Câmara térmica: temperatura de cada componente a partir da potência que dissipa.

Fichas `[[termico]]` por encapsulamento (`biblioteca/termicos/`, formato no LEIA-ME.md
de lá): θJA, temperatura máxima e potência máxima. A potência vem da solução DC da
placa inteira (`dc.py`), com o estado atual dos GPIOs.

Primeira aproximação (PR 3 do plano): regime permanente e sem condução entre peças,
T = T_ambiente + P · θJA. A grelha térmica (cobre e FR4) vem depois.

Procura-se na pasta do pcbsim, na do utilizador (`~/.pcbsim/biblioteca/termicos/`) e
na do projeto (`<projeto>/pcbsim-biblioteca/termicos/`); com o mesmo id, ganha a última.
"""

from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, field
from functools import lru_cache
from importlib import resources
from pathlib import Path

from .board import Aviso
from .netlist import Component, Netlist

T_AMBIENTE = 25.0
MARGEM_C = 10.0  # aviso quando fica a menos disto da temperatura máxima
P_MINIMA = 1e-3  # abaixo de 1 mW não vale a pena pedir ficha
PASTA_PROJETO = Path("pcbsim-biblioteca") / "termicos"


class ErroFicha(ValueError):
    pass


@dataclass
class FichaTermica:
    id: str
    theta_ja: float  # °C/W
    t_max: float  # °C
    descricao: str = ""
    p_max: float | None = None
    theta_jc: float | None = None
    prioridade: int = 50
    reconhecer: dict[str, list[str]] = field(default_factory=dict)
    fonte: str = ""
    origem: str = ""

    def __post_init__(self):
        self._re = {k: [re.compile(p, re.IGNORECASE) for p in (v if isinstance(v, list) else [v])] for k, v in self.reconhecer.items()}

    def pontua(self, comp: Component) -> int:
        fp = comp.footprint or ""
        nome_fp = fp.split(":", 1)[-1]
        textos = {"footprint": [fp, nome_fp], "valor": [comp.value, *(v for k, v in comp.fields.items() if re.search(r"mpn|part|lcsc|pn$", k, re.IGNORECASE))]}
        for k, pats in self._re.items():
            if k in textos and any(p.search(t) for p in pats for t in textos[k] if t):
                return self.prioridade + (10 if k == "valor" else 0)
        return 0

    def para_dict(self) -> dict:
        return {"id": self.id, "descricao": self.descricao, "theta_ja_c_w": self.theta_ja, "t_max_c": self.t_max,
                "p_max_w": self.p_max, "fonte": self.fonte, "origem": self.origem}


def ficha(d: dict, origem: str = "") -> FichaTermica:
    fid = str(d.get("id") or "").strip()
    if not fid:
        raise ErroFicha("falta o id")
    try:
        theta, tmax = float(d["theta_ja_c_w"]), float(d["t_max_c"])
    except (KeyError, TypeError, ValueError):
        raise ErroFicha(f"{fid}: theta_ja_c_w e t_max_c são obrigatórios (números)") from None
    if theta <= 0:
        raise ErroFicha(f"{fid}: theta_ja_c_w tem de ser positivo")
    rec = d.get("reconhecer") or {}
    if not isinstance(rec, dict) or not any(k in rec for k in ("footprint", "valor")):
        raise ErroFicha(f"{fid}: falta reconhecer.footprint ou reconhecer.valor")
    try:
        f = FichaTermica(fid, theta, tmax, str(d.get("descricao") or ""), float(d["p_max_w"]) if d.get("p_max_w") else None,
                         float(d["theta_jc_c_w"]) if d.get("theta_jc_c_w") else None, int(d.get("prioridade", 50)), rec,
                         str(d.get("fonte") or ""), origem)
    except re.error as e:
        raise ErroFicha(f"{fid}: expressão regular inválida ({e})") from None
    return f


@dataclass
class Catalogo:
    fichas: dict[str, FichaTermica] = field(default_factory=dict)
    erros: list[str] = field(default_factory=list)

    def para(self, comp: Component) -> FichaTermica | None:
        best, score = None, 0
        for f in self.fichas.values():
            s = f.pontua(comp)
            if s > score:
                best, score = f, s
        return best


def dir_utilizador() -> Path:
    casa = Path(os.environ.get("PCBSIM_CASA") or Path.home() / ".pcbsim").expanduser()
    return casa / "biblioteca" / "termicos"


@lru_cache(maxsize=1)
def _do_pcbsim() -> tuple[tuple[str, str], ...]:
    pasta = resources.files("pcbsim").joinpath("biblioteca").joinpath("termicos")
    return tuple((f.name, f.read_text(encoding="utf-8")) for f in sorted(pasta.iterdir(), key=lambda f: f.name) if f.name.endswith(".toml"))


def _ler(texto: str, origem: str, cat: Catalogo) -> None:
    try:
        doc = tomllib.loads(texto)
    except tomllib.TOMLDecodeError as e:
        cat.erros.append(f"{origem}: não é TOML válido ({e})")
        return
    for i, d in enumerate(doc.get("termico", []), 1):
        try:
            f = ficha(d, origem)
        except ErroFicha as e:
            cat.erros.append(f"{origem}, [[termico]] n.º {i}: {e}")
            continue
        cat.fichas[f.id] = f


def catalogo(pasta_projeto: str | Path | None = None) -> Catalogo:
    cat = Catalogo()
    for nome, texto in _do_pcbsim():
        _ler(texto, f"pcbsim/biblioteca/termicos/{nome}", cat)
    pastas = [dir_utilizador()]
    if pasta_projeto is not None:
        pastas.append(Path(pasta_projeto) / PASTA_PROJETO)
    for pasta in pastas:
        if pasta.is_dir():
            for f in sorted(pasta.glob("*.toml")):
                try:
                    _ler(f.read_text(encoding="utf-8"), str(f), cat)
                except OSError as e:
                    cat.erros.append(f"{f}: {e}")
    return cat


# --- temperaturas ---------------------------------------------------------------------


@dataclass
class Termica:
    """As fichas de cada peça da placa, escolhidas uma vez."""

    nl: Netlist
    fichas: dict[str, FichaTermica]  # ref -> ficha
    t_ambiente: float = T_AMBIENTE

    @classmethod
    def construir(cls, nl: Netlist, cat: Catalogo, t_ambiente: float = T_AMBIENTE) -> Termica:
        fichas = {}
        for comp in nl.components.values():
            f = cat.para(comp)
            if f is not None:
                fichas[comp.ref] = f
        return cls(nl, fichas, t_ambiente)

    def calcular(self, sol, t_ambiente: float | None = None) -> dict[str, dict]:
        """ref -> {p_w, t_c, t_max_c, margem_c, estado, ficha}. estado: ok | quente | excesso | sem_ficha."""
        ta = self.t_ambiente if t_ambiente is None else float(t_ambiente)
        out: dict[str, dict] = {}
        for ref, c in sol.componentes.items():
            p = float(c.get("p_w") or 0.0)
            f = self.fichas.get(ref)
            if f is None:
                if p >= P_MINIMA:
                    out[ref] = {"p_w": p, "t_c": None, "estado": "sem_ficha"}
                continue
            t = ta + p * f.theta_ja
            estado = "ok"
            if t > f.t_max or (f.p_max and p > f.p_max):
                estado = "excesso"
            elif t > f.t_max - MARGEM_C or (f.p_max and p > 0.8 * f.p_max):
                estado = "quente"
            out[ref] = {"p_w": p, "t_c": t, "t_max_c": f.t_max, "p_max_w": f.p_max, "margem_c": f.t_max - t, "estado": estado, "ficha": f.id}
        return out


def avisos(temps: dict[str, dict], contexto: str = "") -> list[Aviso]:
    out = []
    n = lambda x, c=0: f"{x:.{c}f}".replace(".", ",")
    for ref, d in sorted(temps.items(), key=lambda kv: -(kv[1].get("t_c") or 0)):
        if d["estado"] == "excesso":
            extra = f" e dissipa {n(d['p_w'] * 1000)} mW (máx. {n(d['p_max_w'] * 1000)} mW)" if d.get("p_max_w") and d["p_w"] > d["p_max_w"] else ""
            out.append(Aviso("erro", f"{ref}: chega a {n(d['t_c'])} °C, acima do máximo ({n(d['t_max_c'])} °C){extra}{contexto}.", [ref], "termica"))
        elif d["estado"] == "quente":
            out.append(Aviso("aviso", f"{ref}: chega a {n(d['t_c'])} °C, perto do máximo ({n(d['t_max_c'])} °C){contexto}.", [ref], "termica"))
    sem = sorted(r for r, d in temps.items() if d["estado"] == "sem_ficha" and d["p_w"] >= 0.05)
    if sem:
        out.append(Aviso("info", f"Peças que dissipam mais de 50 mW sem ficha térmica: {', '.join(sem)}.", sem, "termica"))
    return out


def resumo(temps: dict[str, dict]) -> dict:
    """Para a janela: valores arredondados e o intervalo de temperaturas."""
    ts = [d["t_c"] for d in temps.values() if d.get("t_c") is not None]
    return {
        "pecas": {r: {k: (round(v, 4) if isinstance(v, float) else v) for k, v in d.items()} for r, d in temps.items()},
        "min_c": round(min(ts), 2) if ts else None,
        "max_c": round(max(ts), 2) if ts else None,
    }
