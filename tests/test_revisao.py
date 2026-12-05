"""Pontos a rever num .pcb_sim (o que a IA deve corrigir, mesmo sem erros)."""

from pcbsim import revisao
from pcbsim.board import Ambiente, Mcu, Periferico
from pcbsim.netlist import Component, Netlist, Pin


def _placa_pre_carga():
    j1 = Component("J1", "LV", "Connector_Generic:Conn_02x08", pins={
        "4": Pin("4", "Pin_4", "/SDC_OUT"), "5": Pin("5", "Pin_5", "/AIR_P_LS"), "6": Pin("6", "Pin_6", "/PRE_LS"),
        "7": Pin("7", "Pin_7", "/AUX_AIRN_RAW"), "8": Pin("8", "Pin_8", "/CAN_H"), "10": Pin("10", "Pin_10", "/AIR_N_LS"),
        "12": Pin("12", "Pin_12", "/AUX_AIRP_RAW"), "13": Pin("13", "Pin_13", "/AUX_PRE_RAW")})
    j7 = Component("J7", "PRE", "Connector_Generic:Conn_01x02", pins={"1": Pin("1", "Pin_1", "/PRE_IN")})
    nl = Netlist(components={"J1": j1, "J7": j7})

    def ext(tipo, pino, nome, g):
        det = {"nome": nome, **({"saida": "low-side"} if nome.endswith("_LS") else {})}
        return Periferico(tipo, pino, g, "alto", "/" + nome, det, local="externo", conector=pino)

    adc = Periferico("adc_isolado", "U5", -1, "", "", {"canais": [
        {"canal": 0, "net": "/TS_POS", "conectores": ["J5.1"]}, {"canal": 1, "net": "/HV_OUT", "conectores": ["J8.1"]}]})
    per = [adc, ext("sinal", "J1.4", "SDC_OUT", 8), ext("sinal", "J1.5", "AIR_P_LS", 16), ext("sinal", "J1.6", "PRE_LS", 15),
           ext("sinal", "J1.10", "AIR_N_LS", 47), ext("entrada", "J1.7", "AUX_AIRN_RAW", 17),
           ext("entrada", "J1.12", "AUX_AIRP_RAW", 18), ext("entrada", "J1.13", "AUX_PRE_RAW", 21)]
    amb = Ambiente(Mcu("U2", "esp32s3", "ESP32-S3-WROOM-1"), per, [], pecas={"U3": "transceiver-can"})
    return amb, nl


def test_sugere_can_e_sistema_de_tracao():
    amb, nl = _placa_pre_carga()
    pontos = revisao.rever(amb, nl)
    can = next(p for p in pontos if "nó CAN" in p)
    assert 'conector = "J1.8"' in can
    tracao = next(p for p in pontos if "sistema de tração" in p)
    for linha in ('acumulador = "J5.1"', 'veiculo = "J8.1"', 'entrada_pre = "J7.1"', 'sdc = "J1.4"', 'saida_pre = "J1.6"',
                  'saida_air_mais = "J1.5"', 'saida_air_menos = "J1.10"', 'aux_pre = "J1.13"', 'aux_air_mais = "J1.12"',
                  'aux_air_menos = "J1.7"'):
        assert linha in tracao, linha
    assert "# acumulador_v" in tracao  # a tensão do TS não se inventa


def test_direcao_pelo_firmware_e_sinal_repetido():
    from pcbsim.pinos_firmware import Resultado, Uso

    amb, nl = _placa_pre_carga()
    amb.perifericos.append(Periferico("sinal", "J2.2", 8, "alto", "/SDC_OUT", {"nome": "SDC_OUT"}, local="externo", conector="J2.2"))
    usos = Resultado(pasta=None, usos=[Uso(8, "analogico", "main.cpp", 10, "analogRead(PIN_SDC)")])
    pontos = revisao.rever(amb, nl, usos=usos)
    assert any("J1.4 (J1.4, GPIO8): está como `sinal`, mas o firmware usa-o como analogico (analogRead(PIN_SDC) em main.cpp:10)" in p for p in pontos)
    assert any(p.startswith("J1.4, J2.2 estão todos na net SDC_OUT") for p in pontos)
