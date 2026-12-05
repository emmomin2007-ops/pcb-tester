"""ngspice dentro do pcbsim (spice.py). Saltados sem a libngspice (no Mac: brew install libngspice)."""

import math

import pytest

from pcbsim import spice


def test_procura_a_biblioteca(monkeypatch, tmp_path):
    falsa = tmp_path / "libngspice-falsa.so"
    falsa.write_bytes(b"nao e uma biblioteca")
    monkeypatch.setenv("PCBSIM_NGSPICE", str(falsa))
    assert spice.candidatos()[0] == falsa
    assert spice.encontrar() == falsa
    with pytest.raises(spice.ErroSpice, match="não consegui carregar"):
        spice.Ngspice(falsa)


@pytest.fixture(scope="module")
def ng():
    try:
        return spice.Ngspice.carregar()
    except spice.ErroSpice as e:
        pytest.skip(str(e))


def test_ponto_de_funcionamento(ng):
    r = ng.correr("divisor\nV1 a 0 DC 5\nR1 a b 1k\nR2 b 0 1k", "op")
    assert r["v(b)"][0] == pytest.approx(2.5)
    assert ng.versao
    assert r["b"] == r["v(b)"] and r["i(v1)"][0] == pytest.approx(-2.5e-3)  # a corrente entra no + da fonte


def test_transitorio_rc(ng):
    # RC de 1 ms com um degrau de 0 a 1 V: em t = τ, 63,2 %.
    r = ng.correr("rc\nV1 a 0 PULSE(0 1 0 1n 1n 1 2)\nR1 a b 1k\nC1 b 0 1u", "tran 10u 5m")
    t, v = r["time"], r["v(b)"]
    k = min(range(len(t)), key=lambda i: abs(t[i] - 1e-3))
    assert v[k] == pytest.approx(1 - math.exp(-1), abs=0.02)
    assert v[-1] == pytest.approx(1 - math.exp(-5), abs=0.01)


def test_netlist_errada(ng):
    with pytest.raises(spice.ErroSpice):
        ng.correr("mau\nX1 a 0 naoexiste\nV1 a 0 1\nR1 a 0 1k", "op")
    # depois de um erro continua a funcionar
    assert ng.correr("bom\nV1 a 0 1\nR1 a 0 1k", "op")["v(a)"][0] == pytest.approx(1)
