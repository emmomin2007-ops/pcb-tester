"""Regras dos ícones (src/pcbsim/ui/icones/LEIA-ME.md) e do logótipo (src/pcbsim/ui/logotipo.svg)."""

from __future__ import annotations

import importlib.util
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from pcbsim import estaticos, projeto_sim

RAIZ = Path(__file__).resolve().parents[1]
UI = RAIZ / "src" / "pcbsim" / "ui"
PASTA = UI / "icones"
NS = "{http://www.w3.org/2000/svg}"
ICONES = sorted(p for p in PASTA.glob("*.svg") if not p.name.startswith("_"))
RAIZ_SVG = {
    "viewBox": "0 0 24 24",
    "fill": "none",
    "stroke": "currentColor",
    "stroke-width": "2",
    "stroke-linecap": "round",
    "stroke-linejoin": "round",
}
FERRAMENTAS = {"inicio", "preparar", "simular", "osciloscopio", "termica", "multimetro", "pcbsim"}


def _categorias_app_js() -> dict[str, str]:
    js = (UI / "app.js").read_text(encoding="utf-8")
    bloco = re.search(r"const CATEGORIA_ICONE = \{(.*?)\};", js, re.S)
    assert bloco, "app.js sem CATEGORIA_ICONE"
    return dict(re.findall(r'(\w+): "(\w+)"', bloco.group(1)))


def test_ha_icones():
    assert len(ICONES) >= 20


@pytest.mark.parametrize("caminho", ICONES, ids=lambda p: p.name)
def test_icone_segue_as_regras(caminho: Path):
    assert re.fullmatch(r"[a-z0-9]+(_[a-z0-9]+)*\.svg", caminho.name), "nome: minúsculas, sem acentos, _ entre palavras"
    texto = caminho.read_text(encoding="utf-8")
    assert "<!--" not in texto and 'id="guias"' not in texto, "apaga as guias e os comentários do modelo"
    raiz = ET.fromstring(texto)
    assert raiz.tag == f"{NS}svg"
    for k, v in RAIZ_SVG.items():
        assert raiz.get(k) == v, f"{k} tem de ser {v!r} no <svg>"
    assert raiz.get("width") is None and raiz.get("height") is None, "o tamanho dá-o quem usa o ícone"
    for el in raiz.iter():
        tag = el.tag.replace(NS, "")
        assert tag in {"svg", "g", "path", "circle", "rect", "line", "polyline", "ellipse"}, f"elemento <{tag}> não permitido"
        for at in ("fill", "stroke"):
            v = el.get(at)
            assert v in (None, "none", "currentColor"), f"{at}={v!r}: as cores vêm de fora (currentColor)"
        assert el.get("stroke-width") in (None, "2"), "traço sempre de 2"
        assert el.get("style") is None and el.get("opacity") is None and el.get("transform") is None
        for at in ("x", "y", "cx", "cy"):
            if el.get(at) is not None:
                assert 1 <= float(el.get(at)) <= 23, f"{at} fora da grelha 24×24"


def test_modelo_tem_guias_e_atributos():
    texto = (PASTA / "_modelo.svg").read_text(encoding="utf-8")
    raiz = ET.fromstring(texto)
    for k, v in RAIZ_SVG.items():
        assert raiz.get(k) == v
    assert raiz.find(f"{NS}g[@id='guias']") is not None
    assert raiz.find(f"{NS}g[@id='desenho']") is not None


def test_cada_tipo_tem_icone_e_categoria():
    categorias = _categorias_app_js()
    nomes = {p.stem for p in ICONES}
    for tipo in projeto_sim.TIPOS:
        assert tipo in categorias, f"o tipo {tipo!r} não tem categoria em CATEGORIA_ICONE (app.js)"
    for nome, cat in categorias.items():
        assert nome in nomes, f"CATEGORIA_ICONE fala de {nome!r} mas não há ui/icones/{nome}.svg"
        assert cat in {"energia", "saida", "entrada", "comunicacao"}
    assert nomes - set(categorias) <= FERRAMENTAS, "ícone sem uso: liga-o em CATEGORIA_ICONE ou nas ferramentas"


def test_icones_servidos_sem_o_modelo():
    t = estaticos.tabela({})
    assert t["/icones/fonte.svg"] == "ui/icones/fonte.svg"
    assert "/icones/_modelo.svg" not in t
    assert t["/logotipo.svg"] == "ui/logotipo.svg"
    assert estaticos.ler(t["/icones/pcbsim.svg"]).startswith(b"<svg")


def _icone_py():
    spec = importlib.util.spec_from_file_location("icone_mac", RAIZ / "empacotar" / "mac" / "icone.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_logotipo_le_se_para_o_icns():
    icone = _icone_py()
    lado, ops = icone.operacoes((UI / "logotipo.svg").read_text(encoding="utf-8"))
    assert lado == 1024
    assert ops[0]["forma"] == "rect" and "gradiente" in ops[0]["fill"]
    pista = [o for o in ops if o["forma"] == "path"]
    assert len(pista) == 1 and pista[0]["stroke"][:3] == pytest.approx((0x2F / 255, 0x7F / 255, 0xD8 / 255))
    assert pista[0]["pontos"][0] == (232, 620) and pista[0]["pontos"][-1] == (792, 404)


def test_logotipo_recusa_o_que_o_icns_nao_desenha():
    icone = _icone_py()
    base = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">{}</svg>'
    with pytest.raises(ValueError):
        icone.operacoes(base.format('<path d="M1 1 C2 2 3 3 4 4" stroke="#000000" stroke-linecap="round" stroke-linejoin="round"/>'))
    with pytest.raises(ValueError):
        icone.operacoes(base.format('<text>x</text>'))
    with pytest.raises(ValueError):
        icone.operacoes(base.format('<circle cx="5" cy="5" r="2" fill="red"/>'))
