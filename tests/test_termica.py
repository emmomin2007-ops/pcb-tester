"""Câmara térmica (termica.py): fichas por encapsulamento e temperatura de cada peça."""

import json
import urllib.request
from pathlib import Path

import pytest
from test_entradas import EX, _amb_pot

from pcbsim import servidor_mcp, termica
from pcbsim.netlist import Component
from pcbsim.server import serve
from pcbsim.sim import Preparacao


def test_fichas_do_pcbsim_sao_validas():
    cat = termica.catalogo()
    assert not cat.erros
    assert {"R_0603", "SOT-223", "LED_0805", "rele-cubo", "ESP32-WROOM"} <= set(cat.fichas)
    r = cat.para(Component("R1", "330", footprint="Resistor_SMD:R_0805_2012Metric_Pad1.20x1.40mm_HandSolder"))
    assert r.id == "R_0805" and r.p_max == 0.125 and r.theta_ja == pytest.approx(85 / 0.125)
    assert cat.para(Component("U1", "AMS1117-3.3", footprint="local_lib:SOT-223-3_TabPin2")).id == "SOT-223"
    assert cat.para(Component("Q1", "BC847", footprint="Package_TO_SOT_SMD:SOT-23")).id == "SOT-23"
    assert cat.para(Component("U9", "X", footprint="Package_TO_SOT_SMD:SOT-23-5")).id == "SOT-23-5-6"
    assert cat.para(Component("H1", "", footprint="MountingHole:MountingHole_3.2mm_M3")) is None


def test_ficha_do_projeto_ganha(tmp_path):
    pasta = tmp_path / "pcbsim-biblioteca" / "termicos"
    pasta.mkdir(parents=True)
    (pasta / "meu.toml").write_text(
        '[[termico]]\nid = "AMS1117-cobre"\nreconhecer.valor = ["AMS1117"]\ntheta_ja_c_w = 45\nt_max_c = 125\nprioridade = 80\n'
        '[[termico]]\nid = "mau"\ntheta_ja_c_w = 10\nt_max_c = 100\n', encoding="utf-8")
    cat = termica.catalogo(tmp_path)
    assert cat.para(Component("U1", "AMS1117-3.3", footprint="SOT-223")).id == "AMS1117-cobre"
    assert any("mau" in e and "reconhecer" in e for e in cat.erros)


def _temps(amb, nivel):
    en, pl = amb.energia, amb.dc
    est = en.passo({g: nivel for g in en.consumo_gpio})
    return amb.termica.calcular(pl.resolver({g: nivel for g in pl.gpio_net}, est.tensoes, est))


def test_reles_aquecem_quando_ligados():
    _, amb = _amb_pot(EX / "reles-4-canais")
    ligados, desligados = _temps(amb, "0"), _temps(amb, "1")
    k1 = ligados["K1"]
    assert k1["p_w"] == pytest.approx(5 * 5 / 70, rel=0.05)
    # θJA da bobina (60 °C/W) mais o que os outros relés aquecem a placa por baixo (grelha térmica).
    assert 2 < k1["vizinhos_c"] < 20
    assert k1["t_c"] == pytest.approx(25 + k1["p_w"] * 60 + k1["vizinhos_c"], rel=1e-6) and k1["estado"] == "ok"
    kd = desligados["K1"]
    assert kd["vizinhos_c"] < 3 and kd["t_c"] == pytest.approx(25 + kd["vizinhos_c"])
    quente = max(ligados, key=lambda r: ligados[r].get("t_c") or 0)
    assert quente.startswith("K")  # as bobinas são o mais quente
    assert not [a for a in amb.avisos if a.tipo == "termica" and a.gravidade == "erro"]


def test_avisos_de_excesso():
    temps = {"R5": {"p_w": 0.2, "t_c": 195.0, "t_max_c": 155.0, "p_max_w": 0.1, "margem_c": -40, "estado": "excesso", "ficha": "R_0603"},
             "U2": {"p_w": 0.4, "t_c": None, "estado": "sem_ficha"}}
    av = termica.avisos(temps)
    assert av[0].gravidade == "erro" and "R5" in av[0].mensagem and "195 °C" in av[0].mensagem and "200 mW" in av[0].mensagem
    assert any(a.gravidade == "info" and "U2" in a.mensagem for a in av)


def test_janela_e_mcp():
    _, amb = _amb_pot(EX / "reles-4-canais")
    sim = Preparacao(amb, Path("/nao/existe.bin"), qemu="/bin/true")
    st = sim.runner.tracker.state
    for g in (21, 19, 18, 5):
        st.enable |= 1 << g  # a 0: relés ligados
    httpd = serve(sim, port=0)
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{httpd.server_address[1]}/termica", json.dumps({"ambiente_c": 40}).encode(),
                                     {"Content-Type": "application/json"})
        with urllib.request.urlopen(req) as r:
            d = json.loads(r.read())
        k1 = d["pecas"]["K1"]
        assert d["ambiente_c"] == 40 and k1["t_c"] == pytest.approx(40 + 0.357 * 60 + k1["vizinhos_c"], abs=1)
        assert "mapa" not in d  # só quando a janela o pede
        assert d["max_c"] == pytest.approx(max(p["t_c"] for p in d["pecas"].values() if p.get("t_c") is not None), abs=0.01)
        req = urllib.request.Request(f"http://127.0.0.1:{httpd.server_address[1]}/termica", json.dumps({"ambiente_c": 40, "mapa": True}).encode(),
                                     {"Content-Type": "application/json"})
        with urllib.request.urlopen(req) as r:
            m = json.loads(r.read())["mapa"]
        assert len(m["t"]) == m["ny"] and len(m["t"][0]) == m["nx"] and 40 < m["max_c"] < d["max_c"]
    finally:
        httpd.shutdown()
    r = servidor_mcp.tratar({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
        "name": "temperaturas", "arguments": {"projeto": str(EX / "reles-4-canais"), "gpios": {"21": "0"}}}})
    texto = r["result"]["content"][0]["text"]
    assert not r["result"]["isError"] and texto.splitlines()[1].startswith("K1: 4") and "das vizinhas" in texto and "Placa (grelha de" in texto
