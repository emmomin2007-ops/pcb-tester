"""Análise determinística da placa: encontra o MCU e os periféricos ligados.

Na fase 1 esta etapa passa a ser feita pela IA (via MCP), que produz o mesmo
ficheiro de ambiente. Aqui ficam as regras simples que bastam para a fase 0 e
que continuam a servir de base às verificações sem IA.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from .netlist import Component, Netlist

GROUND_NETS = re.compile(r"^(GND|GNDD|GNDA|DGND|AGND|VSS|0)$", re.I)
SUPPLY_NETS = re.compile(r"^\+?(\d+V\d*|\d+V|VCC|VDD|3V3|5V|VBUS|VIN)$", re.I)

# Nomes de pinos do ESP32 que não seguem o padrão IOn / GPIOn.
ESP32_SPECIAL = {
    "TXD0": 1, "TX": 1, "U0TXD": 1,
    "RXD0": 3, "RX": 3, "U0RXD": 3,
    "SENSOR_VP": 36, "SVP": 36, "SENSOR_VN": 39, "SVN": 39,
}


@dataclass
class Mcu:
    ref: str
    familia: str
    modelo: str
    gpio_por_pino: dict[str, int] = field(default_factory=dict)  # número do pino -> GPIO


@dataclass
class Periferico:
    tipo: str
    ref: str
    gpio: int
    ativo: str  # "alto" ou "baixo"
    net: str
    detalhes: dict = field(default_factory=dict)


@dataclass
class Aviso:
    gravidade: str  # "erro" | "aviso" | "info"
    mensagem: str
    refs: list[str] = field(default_factory=list)


@dataclass
class Ambiente:
    """Configuração do ambiente de simulação (o que a IA vai produzir na fase 1)."""

    mcu: Mcu | None
    perifericos: list[Periferico]
    avisos: list[Aviso]

    def to_dict(self) -> dict:
        return {
            "versao": 1,
            "mcu": asdict(self.mcu) if self.mcu else None,
            "perifericos": [asdict(p) for p in self.perifericos],
            "avisos": [asdict(a) for a in self.avisos],
        }


def esp32_gpio(pin_name: str) -> int | None:
    """'IO2' -> 2, 'GPIO13' -> 13, 'TXD0/IO1' -> 1, 'SENSOR_VP' -> 36."""
    for part in re.split(r"[/,]", pin_name.upper()):
        part = part.strip()
        m = re.fullmatch(r"(?:GPIO|IO|P)(\d{1,2})", part)
        if m:
            return int(m.group(1))
        if part in ESP32_SPECIAL:
            return ESP32_SPECIAL[part]
    return None


def find_mcu(nl: Netlist) -> Mcu | None:
    for comp in nl.components.values():
        text = f"{comp.lib_id} {comp.value}".upper()
        if "ESP32" in text and not re.search(r"ESP32-?(S2|S3|C2|C3|C5|C6|H2|P4)", text):
            gpios = {}
            for num, pin in comp.pins.items():
                g = esp32_gpio(pin.name)
                if g is not None:
                    gpios[num] = g
            return Mcu(ref=comp.ref, familia="esp32", modelo=comp.value or comp.lib_id, gpio_por_pino=gpios)
    return None


def _is_led(c: Component) -> bool:
    return bool(re.search(r"LED", f"{c.lib_id} {c.value}", re.I)) and c.ref.upper().startswith(("D", "LED"))


def _is_resistor(c: Component) -> bool:
    return c.ref.upper().startswith("R") and len(c.pins) == 2 and not c.ref.upper().startswith("RL")


def _led_pins(c: Component):
    a = c.pin_by_name("A") or c.pins.get("2")
    k = c.pin_by_name("K") or c.pins.get("1")
    return a, k


def _gpio_on_net(nl: Netlist, mcu: Mcu, net: str) -> int | None:
    for comp, pin in nl.members(net):
        if comp.ref == mcu.ref and pin.number in mcu.gpio_por_pino:
            return mcu.gpio_por_pino[pin.number]
    return None


def _trace_to_gpio(nl: Netlist, mcu: Mcu, net: str, exclude: str):
    """Procura um GPIO na net, diretamente ou através de uma resistência em série."""
    g = _gpio_on_net(nl, mcu, net)
    if g is not None:
        return g, net, None
    for comp, pin in nl.members(net):
        if comp.ref == exclude or not _is_resistor(comp):
            continue
        other = next(p for p in comp.pins.values() if p.number != pin.number)
        if other.net and other.net != net:
            g = _gpio_on_net(nl, mcu, other.net)
            if g is not None:
                return g, other.net, comp
    return None, None, None


def analyse(nl: Netlist) -> Ambiente:
    avisos: list[Aviso] = []
    mcu = find_mcu(nl)
    perifericos: list[Periferico] = []
    if mcu is None:
        avisos.append(Aviso("erro", "Não encontrei nenhum ESP32 no esquemático."))
        return Ambiente(None, [], avisos)

    for comp in sorted(nl.components.values(), key=lambda c: c.ref):
        if not _is_led(comp):
            continue
        a, k = _led_pins(comp)
        if not a or not k or not a.net or not k.net:
            avisos.append(Aviso("aviso", f"{comp.ref}: LED com pinos por ligar.", [comp.ref]))
            continue
        # GPIO no ânodo e cátodo à massa: acende com nível alto.
        g, gnet, res = _trace_to_gpio(nl, mcu, a.net, comp.ref)
        if g is not None and GROUND_NETS.match(k.net or ""):
            ativo = "alto"
        else:
            g, gnet, res = _trace_to_gpio(nl, mcu, k.net, comp.ref)
            ativo = "baixo" if g is not None else ""
        if g is None:
            avisos.append(Aviso("info", f"{comp.ref}: LED não está ligado a um GPIO do {mcu.ref}.", [comp.ref]))
            continue
        detalhes = {"cor": _led_colour(comp.value)}
        if res is None:
            avisos.append(
                Aviso("erro", f"{comp.ref} está ligado ao GPIO{g} sem resistência em série.", [comp.ref, mcu.ref])
            )
        else:
            detalhes["resistencia"] = {"ref": res.ref, "valor": res.value}
        perifericos.append(Periferico("led", comp.ref, g, ativo, gnet or "", detalhes))

    for p in perifericos:
        if p.gpio in (34, 35, 36, 37, 38, 39):
            avisos.append(Aviso("erro", f"{p.ref} usa o GPIO{p.gpio}, que no ESP32 só funciona como entrada.", [p.ref]))
        if p.gpio in (0, 2, 5, 12, 15):
            avisos.append(
                Aviso(
                    "info",
                    f"{p.ref} está no GPIO{p.gpio}, um pino de strapping do ESP32; confirma que o LED não muda o modo de arranque.",
                    [p.ref],
                )
            )
    return Ambiente(mcu, perifericos, avisos)


def _led_colour(value: str) -> str:
    v = value.lower()
    for key, col in [
        ("red", "vermelho"), ("verm", "vermelho"), ("green", "verde"), ("verde", "verde"),
        ("blue", "azul"), ("azul", "azul"), ("yellow", "amarelo"), ("amarel", "amarelo"),
        ("orange", "laranja"), ("white", "branco"), ("branc", "branco"),
    ]:
        if key in v:
            return col
    return "vermelho"
