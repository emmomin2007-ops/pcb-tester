"""A verificação tem de fazer falhar uma placa errada: cobre (com e sem `pcb =`) e sobretensões."""

import re
import shutil
from pathlib import Path

import pytest

from pcbsim import biblioteca, eletrico, kicad, servidor_mcp
from pcbsim.cli import _build, carregar_projeto, main
from pcbsim.netlist import Component

EX = Path(__file__).resolve().parent.parent / "examples"


def _copia(tmp_path, exemplo: str, sem_pcb: bool = False) -> Path:
    d = tmp_path / exemplo
    ignorar = [".pcbsim", "*.kicad_pcb"] if sem_pcb else [".pcbsim"]
    shutil.copytree(EX / exemplo, d, ignore=shutil.ignore_patterns(*ignorar))
    return d


def _mudar(f: Path, antes: str, depois: str) -> Path:
    texto = f.read_text(encoding="utf-8")
    assert texto.count(antes) == 1, antes
    f.write_text(texto.replace(antes, depois), encoding="utf-8")
    return f


def _cortar_pista(pcb: Path, net: int) -> None:
    """Tira os segmentos de cobre de uma net (uma pista em falta na placa)."""
    texto = pcb.read_text(encoding="utf-8")
    novo = re.sub(rf"\n\s*\(segment[^\n]*\(net {net}\)[^\n]*", "", texto)
    assert novo != texto
    pcb.write_text(novo, encoding="utf-8")


def _validar(f: Path, capsys) -> tuple[int, str]:
    codigo = main(["validar", str(f), "--sem-kicad-cli"])
    return codigo, capsys.readouterr().out


def _avisos(alvo):
    cfg, sch, pcb, _, usar = carregar_projeto(alvo)
    nl = kicad.load(sch, use_kicad_cli=False)
    amb, _, _, usada = _build(nl, sch, usar, cfg, pcb)
    return amb, usada


# --- bug 1: sem `pcb =`, a simulação não pode trocar o cobre pelo esquemático em silêncio ---


def test_sem_pcb_no_ficheiro_usa_a_pcb_ao_lado_e_apanha_a_pista_cortada(tmp_path, capsys):
    d = _copia(tmp_path, "blink")
    _cortar_pista(d / "blink.kicad_pcb", 3)  # net 3 = /LED_STATUS
    f = _mudar(d / "blink.pcb_sim", 'pcb = "blink.kicad_pcb"\n', "")
    codigo, saida = _validar(f, capsys)
    assert codigo == 1
    assert "Cobre da PCB:" in saida and "Falta cobre na net LED_STATUS" in saida and "D1 led NÃO FUNCIONA" in saida
    assert '[aviso] O blink.pcb_sim não indica a PCB; usei blink.kicad_pcb' in saida
    assert 'pcb = "blink.kicad_pcb"' in saida and "Resultado: 2 erro(s)" in saida


def test_sem_pcb_nenhuma_e_erro(tmp_path, capsys):
    d = _copia(tmp_path, "blink", sem_pcb=True)
    f = _mudar(d / "blink.pcb_sim", 'pcb = "blink.kicad_pcb"\n', "")
    codigo, saida = _validar(f, capsys)
    assert codigo == 1
    assert "Ligações: as do esquemático; o cobre da PCB não é verificado" in saida
    assert "[erro] Não encontrei a PCB (.kicad_pcb) no blink.pcb_sim nem ao lado de blink.kicad_sch" in saida
    # Simular só o esquemático tem de ser escrito no ficheiro.
    _mudar(f, 'ligacoes = "cobre"', 'ligacoes = "esquema"')
    codigo, saida = _validar(f, capsys)
    assert codigo == 0 and "Não encontrei a PCB" not in saida and "Ligações: as do esquemático" in saida


def test_sem_pcb_pelo_mcp(tmp_path):
    d = _copia(tmp_path, "blink")
    _cortar_pista(d / "blink.kicad_pcb", 3)
    toml = (d / "blink.pcb_sim").read_text(encoding="utf-8").replace('pcb = "blink.kicad_pcb"\n', "")
    t = servidor_mcp.t_escrever_pcb_sim({"caminho": str(d / "novo.pcb_sim"), "conteudo": toml, "apenas_validar": True})
    assert "Falta cobre na net LED_STATUS" in t and "não indica a PCB" in t and "Resultado: 2 erro(s)" in t
    assert not (d / "novo.pcb_sim").exists()


def test_exemplos_sem_erros(capsys):
    for f in sorted(EX.glob("*/*.pcb_sim")):
        codigo, saida = _validar(f, capsys)
        assert codigo == 0 and "Resultado: sem erros" in saida, f


# --- bug 2: sobretensões ---------------------------------------------------------


def test_sobretensao_na_alimentacao_do_esp32(tmp_path, capsys):
    d = _copia(tmp_path, "blink")
    f = _mudar(d / "blink.pcb_sim", "tensao_v = 3.3", "tensao_v = 48")
    codigo, saida = _validar(f, capsys)
    assert codigo == 1
    erros = [l for l in saida.splitlines() if "[erro]" in l]
    # O primeiro erro é a causa (a térmica vem depois).
    assert erros[0].startswith("  [erro] Sobretensão: o U1 recebe 48 V em +3V3, acima do máximo absoluto da alimentação (3,6 V")
    assert "fica destruído" in erros[0]


def test_polaridade_invertida(tmp_path, capsys):
    d = _copia(tmp_path, "blink")
    f = _mudar(d / "blink.pcb_sim", "tensao_v = 3.3", "tensao_v = -12")
    codigo, saida = _validar(f, capsys)
    assert codigo == 1 and "[erro] J2 dá -12 V na net +3V3 (ligada a U1): polaridade invertida" in saida


def test_24v_na_placa_de_reles(tmp_path, capsys):
    d = _copia(tmp_path, "reles-4-canais")
    f = d / "reles-4-canais.pcb_sim"
    # 5,1 V (dentro dos 130 % da bobina e dos 15 V do AMS1117): sem sobretensões.
    _mudar(f, "tensao_v = 5.0", "tensao_v = 5.1")
    assert "Sobretensão" not in _validar(f, capsys)[1]
    _mudar(f, "tensao_v = 5.1", "tensao_v = 24")
    codigo, saida = _validar(f, capsys)
    assert codigo == 1
    for k in ("K1", "K2", "K3", "K4"):
        assert f"[erro] Sobretensão: a bobina de 5 V do {k} fica com 24 V (+5V) quando liga, acima do máximo admissível (6,5 V, 130 % da nominal)" in saida
    assert "[erro] Sobretensão: o U1 (AMS1117-3.3) recebe 24 V na entrada (+5V), acima do máximo absoluto (15 V)" in saida
    # O ESP32 está depois do regulador (3,3 V): não tem sobretensão.
    assert "o U4 recebe" not in saida


def test_gpio_ligado_a_um_rail_acima_do_maximo(tmp_path):
    amb, usada = _avisos(_copia(tmp_path, "blink") / "blink.pcb_sim")
    mcu = usada.components[amb.mcu.ref]
    num = next(n for n, g in amb.mcu.gpio_por_pino.items() if g == 2)
    net = mcu.pins[num].net
    bib = biblioteca.Biblioteca.carregar()
    avisos = eletrico.sobretensoes(usada, bib, amb, {"+3V3": 3.3, net: 5.0})
    assert [a.gravidade for a in avisos] == ["erro"]
    assert "o GPIO2 do U1 está ligado a" in avisos[0].mensagem and "(5 V), acima do máximo de um pino (3,6 V" in avisos[0].mensagem
    assert eletrico.sobretensoes(usada, bib, amb, {"+3V3": 3.3, net: 3.3}) == []


@pytest.mark.parametrize("valor, esperado", [("AMS1117-3.3", 15.0), ("LM1117-3.3", 20.0), ("LD1117S33", 15.0), ("AZ1117-3.3", None)])
def test_limite_por_peca(valor, esperado):
    """Uma ficha que junta peças de fabricantes diferentes tem o máximo por peça; sem número, não se verifica."""
    bib = biblioteca.Biblioteca.carregar()
    r = bib.identificar(Component(ref="U1", value=valor))
    assert r is not None and r.peca.id == "AMS1117-3.3"
    assert r.limite("v_max_entrada_v") == esperado
    assert r.limite("vout_v") == 3.3 and r.limite("nao_existe") is None
