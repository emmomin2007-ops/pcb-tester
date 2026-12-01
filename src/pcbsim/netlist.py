"""Modelo interno único da placa: componentes, pinos e nets.

Todos os importadores (KiCad hoje; Altium, Eagle, EasyEDA mais tarde)
convertem para isto. A simulação nunca lê formatos nativos.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Pin:
    number: str
    name: str = ""
    net: str | None = None


@dataclass
class Component:
    ref: str
    value: str = ""
    lib_id: str = ""
    footprint: str = ""
    fields: dict[str, str] = field(default_factory=dict)
    pins: dict[str, Pin] = field(default_factory=dict)  # por número de pino

    def pin_by_name(self, name: str) -> Pin | None:
        for p in self.pins.values():
            if p.name == name:
                return p
        return None

    def nets(self) -> set[str]:
        return {p.net for p in self.pins.values() if p.net}


@dataclass
class Netlist:
    components: dict[str, Component] = field(default_factory=dict)
    source: str = ""

    @property
    def nets(self) -> dict[str, list[tuple[str, str]]]:
        """net -> [(ref, número do pino), ...]"""
        out: dict[str, list[tuple[str, str]]] = {}
        for comp in self.components.values():
            for p in comp.pins.values():
                if p.net:
                    out.setdefault(p.net, []).append((comp.ref, p.number))
        for v in out.values():
            v.sort()
        return dict(sorted(out.items()))

    def members(self, net: str) -> list[tuple[Component, Pin]]:
        res = []
        for comp in self.components.values():
            for p in comp.pins.values():
                if p.net == net:
                    res.append((comp, p))
        return res

    def to_dict(self) -> dict:
        return {
            "fonte": self.source,
            "componentes": [
                {
                    "ref": c.ref,
                    "valor": c.value,
                    "lib_id": c.lib_id,
                    "footprint": c.footprint,
                    "pinos": {n: {"nome": p.name, "net": p.net} for n, p in sorted(c.pins.items())},
                }
                for c in sorted(self.components.values(), key=lambda c: _ref_key(c.ref))
            ],
            "nets": {k: [f"{r}.{n}" for r, n in v] for k, v in self.nets.items()},
        }


def _ref_key(ref: str):
    import re

    m = re.match(r"([A-Za-z_#]*)(\d*)", ref)
    prefix, num = (m.group(1), m.group(2)) if m else (ref, "")
    return (prefix, int(num) if num else 0, ref)
