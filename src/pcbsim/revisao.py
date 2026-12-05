"""Pontos a rever num `.pcb_sim`: o que não é um erro, mas costuma estar mal.

A validação (`pcbsim validar`, MCP `validar_pcb_sim`/`escrever_pcb_sim`) diz o que
impede a simulação; estes pontos dizem onde o ficheiro provavelmente não descreve a
placa como ela vai ser usada: um pino que o firmware lê marcado como saída, várias
fontes ligadas ao mesmo tempo, o mesmo sinal duas vezes, um nó CAN ou o sistema de
tração que faltam, campos com erros de escrita. Servem sobretudo à IA que escreve o
ficheiro (pelo MCP); a simulação não os usa.
"""

from __future__ import annotations

import re

from . import board
from .board import Ambiente
from .netlist import Netlist

CAMPOS_EXTERNO = {"id", "tipo", "predefinicao", "conector", "gpio", "ativo", "nome", "ligado", "origem", "parametros"}
_GPIO_TIPOS = {"sinal", "led", "botao", "interruptor", "entrada", "analogico"}
_SUGESTAO_TIPO = {
    "entrada": "`entrada` (ou `botao`/`interruptor`, se for um contacto)",
    "analogico": "`analogico`",
    "saida": "`sinal` (ou `led`)",
}


def _onde(usos, gpio: int, papeis: set[str] | None = None) -> str:
    us = [u for u in usos.usos if u.gpio == gpio and (papeis is None or u.papel in papeis)]
    if not us:
        return ""
    u = us[0]
    return f"{u.texto} em {u.onde()}" + (f" e mais {len(us) - 1}" if len(us) > 1 else "")


def _direcao_do_tipo(tipo: str) -> str | None:
    if tipo in ("sinal", "led"):
        return "saida"
    if tipo in ("botao", "interruptor", "entrada"):
        return "entrada"
    if tipo == "analogico":
        return "analogico"
    return None


def rever(amb: Ambiente, nl: Netlist, externos: list[dict] | None = None, usos=None) -> list[str]:
    """Lista de pontos a rever (texto para a IA). `externos` são os [[externo]] do
    ficheiro (para os campos); `usos` é o `pinos_firmware.Resultado` do firmware."""
    out: list[str] = []
    ext = [p for p in amb.perifericos if p.local == "externo"]

    # 1. A direção de cada pino contra o que o firmware faz com ele.
    if usos is not None and usos.usos:
        for p in ext:
            esperado = _direcao_do_tipo(p.tipo)
            if esperado is None or p.gpio < 0:
                continue
            real = usos.direcao(p.gpio)
            nome = f"{p.ref} ({p.conector}, GPIO{p.gpio})"
            if real in (None, "conflito", esperado):
                if real is None and p.tipo in _GPIO_TIPOS and not usos.nao_resolvidos:
                    out.append(f"{nome}: não encontrei o GPIO{p.gpio} no código do firmware; confirma se o pino é usado.")
                continue
            if real == "barramento":
                papeis = sorted({u.papel for u in usos.usos if u.gpio == p.gpio})
                out.append(f"{nome}: o firmware usa o GPIO{p.gpio} como {', '.join(papeis)} ({_onde(usos, p.gpio)}), "
                           f"não como `{p.tipo}`. Se for o barramento, usa o tipo próprio (can, ecra, sensor) ou retira-o.")
                continue
            if esperado == "analogico" and real == "entrada":
                out.append(f"{nome}: o firmware lê-o como digital ({_onde(usos, p.gpio)}); talvez seja {_SUGESTAO_TIPO['entrada']}.")
                continue
            out.append(f"{nome}: está como `{p.tipo}`, mas o firmware usa-o como {real} ({_onde(usos, p.gpio)}). "
                       f"Muda o tipo para {_SUGESTAO_TIPO.get(real, real)}.")

    # 2. Várias fontes ligadas ao mesmo tempo.
    fontes = [p for p in ext if p.tipo in ("fonte", "bateria")]
    if len(fontes) > 1:
        lista = ", ".join(f"{p.ref} ({p.detalhes.get('tensao_v')} V em {p.conector})" for p in fontes)
        out.append(f"Há {len(fontes)} fontes ligadas ao mesmo tempo: {lista}. Na bancada costuma haver só uma; a de tensão "
                   "mais baixa alimenta o MCU por cima dos reguladores. Deixa ligada a entrada principal e põe `ligado = false` nas outras.")

    # 3. O mesmo sinal em dois [[externo]].
    por_net: dict[str, list[str]] = {}
    for p in ext:
        if p.tipo in _GPIO_TIPOS and p.net and not board._is_rail(p.net):
            por_net.setdefault(p.net, []).append(p.ref)
    for net, refs in sorted(por_net.items()):
        if len(refs) > 1:
            out.append(f"{', '.join(refs)} estão todos na net {net.lstrip('/')}: é o mesmo sinal. Deixa um e põe `ligado = false` nos outros.")

    # 4. CAN e sistema de tração (ESP32-S3).
    if amb.mcu is not None and amb.mcu.familia == "esp32s3":
        tipos = {p.tipo for p in ext}
        if "can" not in tipos:
            pino = _pino_por_net(nl, r"CAN_?H(I(GH)?)?$")
            twai = usos is not None and any(u.papel in ("can_tx", "can_rx") for u in usos.usos)
            transceiver = "transceiver-can" in set(amb.pecas.values())
            if pino and (twai or transceiver):
                out.append(f"A placa tem CAN ({'TWAI no firmware' if twai else 'transceiver na placa'}) e o .pcb_sim não tem nó CAN. "
                           f"Junta:\n[[externo]]\nid = \"CAN\"\ntipo = \"can\"\nconector = \"{pino}\"\n\n[externo.parametros]\n"
                           "periodicos = []   # mensagens que o resto do carro envia, ex.: [\"100#01@50\"] (vê no firmware que IDs ele espera)")
        adc = [p for p in amb.perifericos if p.tipo == "adc_isolado"]
        if adc and "pre_carga" not in tipos:
            out.append("A placa tem um ADC isolado (pré-carga) e o .pcb_sim não tem o sistema de tração. Proposta pelas nets "
                       "(confirma cada pino; os que ficaram com ? não os encontrei):\n" + sugerir_pre_carga(amb, nl, adc[0]))

    # 5. Campos com erros de escrita.
    from . import perifericos

    for e in externos or []:
        eid = e.get("id", "?")
        a_mais = sorted(set(e) - CAMPOS_EXTERNO)
        if a_mais:
            out.append(f"{eid}: campo(s) que o pcbsim não conhece: {', '.join(a_mais)} (são ignorados). Campos: {', '.join(sorted(CAMPOS_EXTERNO))}.")
        tipo = e.get("tipo")
        if not tipo and e.get("predefinicao"):
            p = next((q for q in ext if q.ref == eid), None)
            tipo = p.tipo if p is not None else None
        conhecidos = perifericos.PARAMETROS.get(tipo or "")
        par = e.get("parametros") or {}
        if conhecidos is not None and isinstance(par, dict):
            desconhecidos = sorted(set(par) - conhecidos)
            if desconhecidos:
                out.append(f"{eid}: parâmetro(s) que o tipo {tipo} não usa: {', '.join(desconhecidos)} "
                           f"(usa: {', '.join(sorted(conhecidos)) or 'nenhum'}).")
    return out


def _pino_por_net(nl: Netlist, padrao: str) -> str | None:
    """O primeiro pino de um conector numa net cujo nome bate com `padrao`."""
    rx = re.compile(padrao, re.I)
    for comp in sorted(nl.components.values(), key=lambda c: board._natural_ref(c.ref)):
        if not board._is_connector(comp):
            continue
        for num, pin in sorted(comp.pins.items(), key=lambda kv: board._natural_ref(kv[0])):
            if pin.net and rx.search(pin.net.lstrip("/").split("/")[-1]):
                return f"{comp.ref}.{num}"
    return None


_RELES = {
    "pre": r"PRE(?!.*AIR)",
    "air_mais": r"AIR_?(P|POS|PLUS|\+)",
    "air_menos": r"AIR_?(N|NEG|MINUS|-)",
}


def sugerir_pre_carga(amb: Ambiente, nl: Netlist, adc) -> str:
    """Um [[externo]] pre_carga com os pinos tirados dos nomes das nets (para a IA confirmar)."""
    ext = [p for p in amb.perifericos if p.local == "externo"]

    def nome(p) -> str:
        return str(p.detalhes.get("nome") or p.net or "").upper()

    def escolher(tipos: set[str], padrao: str, aux: bool) -> str | None:
        for p in ext:
            n = nome(p)
            if p.tipo in tipos and ("AUX" in n) == aux and re.search(padrao, n):
                return p.conector
        return None

    par: dict[str, str | None] = {}
    canais = adc.detalhes.get("canais") or []
    acc = next((c for c in canais if re.search(r"TS_?P|ACC|ACUM|BAT", c["net"], re.I)), canais[0] if canais else None)
    vei = next((c for c in canais if c is not acc and re.search(r"HV|VEIC|OUT|INV|DC_?LINK", c["net"], re.I)),
               next((c for c in canais if c is not acc), None))
    par["acumulador"] = (acc or {}).get("conectores", [None])[0] if acc and acc.get("conectores") else None
    par["veiculo"] = (vei or {}).get("conectores", [None])[0] if vei and vei.get("conectores") else None
    par["entrada_pre"] = _pino_por_net(nl, r"PRE_?(IN|CH|RES|OUT)?$|PRECH")
    sdc = next((p.conector for p in ext if re.search(r"SDC", nome(p))), None)
    par["sdc"] = sdc or _pino_por_net(nl, r"SDC")
    for r, padrao in _RELES.items():
        par[f"saida_{r}"] = escolher({"sinal"}, padrao, aux=False)
        par[f"aux_{r}"] = escolher({"entrada", "interruptor", "botao"}, padrao, aux=True)
    conector = par["entrada_pre"] or par["acumulador"] or "?"
    linhas = ["[[externo]]", 'id = "TS"', 'tipo = "pre_carga"', f'conector = "{conector}"', "", "[externo.parametros]",
              "# acumulador_v = 600.0   # tensão máxima do TS: confirma (por omissão 600 V)",
              "# c_uf = 200.0           # condensador do inversor: vê a datasheet do inversor (por omissão 200 µF)"]
    for k, v in par.items():
        linhas.append(f'{k} = "{v}"' if v else f'# {k} = "?"')
    linhas.append("# O sdc, as saídas e os aux têm de ser [[externo]] nesses pinos: o sdc um `analogico` (a tensão "
                  "que alimenta as bobinas), as saídas `sinal` e os aux `entrada`.")
    return "\n".join(linhas)
