"""Consumos, reguladores e baterias (energia.py)."""

import shutil
from pathlib import Path

import pytest

from pcbsim import projeto_sim
from pcbsim.cli import carregar_projeto
from pcbsim.sim import Simulacao, SupplyModel
from test_entradas import EX, _amb_pot, _RunnerFalso


def _com(tmp_path, exemplo, ref, **mudar):
    d = tmp_path / exemplo
    shutil.copytree(EX / exemplo, d, ignore=shutil.ignore_patterns(".pcbsim", "*.pcb_sim"))
    cfg, *_ = carregar_projeto(d)
    _, amb = _amb_pot(d)
    cfg.externos = projeto_sim.externos_atuais(amb)
    for e in cfg.externos:
        if e["id"] == ref:
            e.update(mudar)
    projeto_sim.guardar(cfg)
    return _amb_pot(cfg.caminho)[1]


def test_consumo_do_blink():
    _, amb = _amb_pot(EX / "blink" / "blink.pcb_sim")
    en = amb.energia
    assert en.mcu_rail == "+3V3" and en.fixo["+3V3"] == pytest.approx(0.05)
    apagado = en.passo({2: "0", 4: "0"})
    aceso = en.passo({2: "1", 4: "0"})
    assert apagado.fontes["J2"]["corrente_ma"] == pytest.approx(50, abs=0.5)
    assert aceso.fontes["J2"]["corrente_ma"] - apagado.fontes["J2"]["corrente_ma"] == pytest.approx(4.2, abs=0.3)  # D1 via R1
    assert not aceso.brownout and aceso.tensoes["+3V3"] == pytest.approx(3.3)


def test_regulador_dos_reles(tmp_path):
    amb = _com(tmp_path, "reles-4-canais", "USB1", parametros={"tensao_v": 5.0})  # o exemplo pode ter sido editado
    en = amb.energia
    reles = {g: "0" for g in (21, 19, 18, 5)}  # ativos a 0: os quatro relés ligados
    soltos = en.passo({g: "z" for g in en.consumo_gpio})
    ligados = en.passo(reles)
    assert ligados.fontes["USB1"]["corrente_ma"] > soltos.fontes["USB1"]["corrente_ma"] + 4 * 60  # bobinas de ~70 mA
    u1 = ligados.reguladores["U1"]
    assert u1["vin"] == pytest.approx(5.0) and u1["vout"] == pytest.approx(3.3) and not u1["fora_de_regulacao"]
    assert u1["potencia_w"] == pytest.approx((5.0 - 3.3) * u1["corrente_ma"] / 1000, rel=0.01)
    assert "U1" in en.resumo() and "USB1" in en.resumo()


def test_fonte_com_limite(tmp_path):
    amb = _com(tmp_path, "reles-4-canais", "USB1", parametros={"tensao_v": 5.0, "corrente_max_a": 0.2})
    avisos = [a.mensagem for a in amb.avisos if a.tipo == "energia"]
    assert any("USB1" in m and "só dá 200 mA" in m for m in avisos)


def test_bateria_descarrega_e_brownout(tmp_path):
    amb = _com(tmp_path, "blink", "J2", tipo="bateria",
               parametros={"tensao_v": 3.0, "capacidade_mah": 10, "carga_pct": 60})
    sim = Simulacao(amb, Path("/nao/existe.bin"), qemu="/bin/true")
    sim.runner = r = _RunnerFalso()
    r.parado = False
    en = amb.energia
    assert en.fontes[0].tipo == "bateria" and en.fontes[0].celulas == pytest.approx(3.0 / 3.7)
    sim.passo_energia(0)
    bat = next(m for m in sim.models if isinstance(m, SupplyModel))
    assert bat.energia["carga_pct"] == 60 and not sim._brownout
    assert bat.card()["texto"].endswith("60 %")
    # 50 mA durante 36 s acelerados x10 = 5 mAh = metade da bateria de 10 mAh
    en.acelerar = 10
    sim.passo_energia(36)
    assert bat.energia["carga_pct"] == pytest.approx(10, abs=0.5)
    assert sim._brownout and r.parado  # tensão abaixo de 3 V: o ESP32 reinicia e fica parado
    assert sim.entrada("J2", {"carga_pct": 100})  # bateria nova
    assert not sim._brownout and r.resets == 1 and sim.houve_brownout


def test_em_reset_gasta_pouco(tmp_path):
    amb = _com(tmp_path, "blink", "J2", tipo="bateria", parametros={"tensao_v": 3.0, "carga_pct": 30})
    en = amb.energia
    a_correr = en.passo({})
    assert a_correr.brownout and "(brownout)." in a_correr.avisos[-1]
    en.em_reset = True
    em_reset = en.passo({})
    assert em_reset.fontes["J2"]["corrente_ma"] < a_correr.fontes["J2"]["corrente_ma"] - 40


def test_buck_passa_a_potencia_e_nao_a_corrente():
    from pcbsim.energia import Energia, Fonte, Ligacao

    en = Energia(
        [Fonte("J1", "fonte", "12V", 12.0)],
        [Ligacao("U1", "regulador", "12V", "3V3", vout=3.3, dropout=0.5, i_max=3.0, iq=0.0, eficiencia=0.9, vin_nominal=12.0)],
        {}, {"3V3": 0.36}, "3V3", 3.0,
    )
    e = en.passo({})
    assert e.fontes["J1"]["corrente_ma"] == pytest.approx(110, abs=1)  # 0,36 A · 3,3 / (12 · 0,9)
    assert e.reguladores["U1"]["potencia_w"] == pytest.approx(0.132, abs=0.002)


def test_dois_caminhos_por_diodos_fica_o_de_tensao_mais_alta():
    from pcbsim.energia import Energia, Fonte, Ligacao

    en = Energia(
        [Fonte("USB", "fonte", "VBUS", 5.0), Fonte("J1", "fonte", "12V", 12.0)],
        [Ligacao("D3", "diodo", "VBUS", "VIN", queda=0.3), Ligacao("D2", "diodo", "12V", "VIN", queda=0.3)],
        {}, {"VIN": 0.05}, None, 3.0,
    )
    e = en.passo({})
    assert e.tensoes["VIN"] == pytest.approx(11.7) and e.fontes["J1"]["corrente_ma"] == pytest.approx(50)
    assert e.fontes["USB"]["corrente_ma"] == 0


def _sim_reles(amb):
    sim = Simulacao(amb, Path("/nao/existe.bin"), qemu="/bin/true")
    sim.runner = r = _RunnerFalso()
    r.parado = False
    return sim, r, next(m for m in sim.models if m.p.ref == "D1")


def test_led_de_alimentacao_apaga_sem_tensao(tmp_path):
    """Regressão: o LED de alimentação ficava aceso com a fonte a 0 V (e o MCU em brownout)."""
    amb = _com(tmp_path, "reles-4-canais", "USB1", parametros={"tensao_v": 5.0})
    el = next(p for p in amb.perifericos if p.ref == "D1").detalhes["eletrico"]
    assert el["rail"] == "+5V" and 2.0 < el["v_min"] < 5.0  # D1 + R4 de 1 kΩ ligados ao +5V
    sim, r, d1 = _sim_reles(amb)
    eventos = []
    sim.listeners.append(eventos.append)
    sim.passo_energia(0)
    assert d1.ativo and not sim._brownout
    fonte = amb.energia.fontes[0]
    fonte.tensao = 0.0
    sim.passo_energia(0)
    assert not d1.ativo and d1.card()["texto"] == "apagado"
    assert sim._brownout and r.parado
    assert any(e.tipo == "periferico" and e.dados["ref"] == "D1" and not e.dados["aceso"] for e in eventos)
    fonte.tensao = el["v_min"] - 0.1  # abaixo do limiar: ainda não se vê
    sim.passo_energia(0)
    assert not d1.ativo
    fonte.tensao = 5.0
    sim.passo_energia(0)
    assert d1.ativo and not sim._brownout and r.resets == 1


def test_fonte_a_zero_na_janela_apaga_o_led_logo(tmp_path):
    """Mudar a fonte para 0 V no editor (com o firmware a correr) apaga o LED e para o chip."""
    sim, r, _ = _sim_reles(_com(tmp_path / "a", "reles-4-canais", "USB1", parametros={"tensao_v": 5.0}))
    sim.passo_energia(0)
    sem = _com(tmp_path / "b", "reles-4-canais", "USB1", parametros={"tensao_v": 0.0})
    sim.reconfigurar(sem)
    d1 = next(m for m in sim.models if m.p.ref == "D1")
    assert not d1.ativo and sim._brownout and r.parado and sem.energia.em_reset
