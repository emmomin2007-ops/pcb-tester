"""Orquestrador da simulação: liga o MCU emulado aos modelos de periféricos.

Não chama a IA. Lê o ambiente (MCU + periféricos) e corre.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .board import Ambiente, Periferico
from .qemu import GpioState, QemuRunner


@dataclass
class LedModel:
    """Modelo comportamental de um LED ligado a um GPIO."""

    p: Periferico
    aceso: bool = False
    transicoes: int = 0

    def update(self, gpio: GpioState) -> bool:
        level = gpio.level(self.p.gpio)
        driven = gpio.is_output(self.p.gpio)
        on = driven and (level == 1 if self.p.ativo == "alto" else level == 0)
        if on != self.aceso:
            self.aceso = on
            self.transicoes += 1
            return True
        return False

    def card(self) -> dict:
        return {
            "tipo": "led",
            "ref": self.p.ref,
            "gpio": self.p.gpio,
            "cor": self.p.detalhes.get("cor", "vermelho"),
            "aceso": self.aceso,
            "transicoes": self.transicoes,
            "texto": "aceso" if self.aceso else "apagado",
        }


MODELS = {"led": LedModel}


@dataclass
class Evento:
    t: float
    tipo: str  # "serie" | "periferico" | "sistema"
    dados: dict


@dataclass
class Simulacao:
    ambiente: Ambiente
    flash_image: Path
    qemu: str | None = None
    listeners: list[Callable[[Evento], None]] = field(default_factory=list)

    def __post_init__(self):
        self.models = [MODELS[p.tipo](p) for p in self.ambiente.perifericos if p.tipo in MODELS]
        self.serial: list[str] = []
        self._lock = threading.Lock()
        self.runner = QemuRunner(
            self.flash_image, qemu=self.qemu, on_serial=self._on_serial, on_gpio=self._on_gpio
        )

    # --- eventos ---------------------------------------------------------
    def _emit(self, tipo: str, dados: dict) -> None:
        ev = Evento(round(self.runner.elapsed(), 3), tipo, dados)
        for fn in list(self.listeners):
            try:
                fn(ev)
            except Exception:  # um ouvinte com erro não pode parar a simulação
                pass

    def _on_serial(self, line: str) -> None:
        with self._lock:
            self.serial = (self.serial + [line])[-500:]
        self._emit("serie", {"linha": line})

    def _on_gpio(self, state: GpioState, gpio: int, level: int) -> None:
        for m in self.models:
            if m.p.gpio == gpio and m.update(state):
                self._emit("periferico", m.card())

    # --- controlo --------------------------------------------------------
    def start(self) -> None:
        self.runner.start()
        self._emit("sistema", {"estado": "a correr"})

    def stop(self) -> None:
        self.runner.stop()
        self._emit("sistema", {"estado": "parado"})

    def snapshot(self) -> dict:
        with self._lock:
            serial = list(self.serial[-200:])
        return {
            "mcu": self.ambiente.mcu.modelo if self.ambiente.mcu else None,
            "tempo": round(self.runner.elapsed(), 1),
            "a_correr": self.runner.running(),
            "perifericos": [m.card() for m in self.models],
            "avisos": [a.__dict__ for a in self.ambiente.avisos],
            "serie": serial,
        }

    def wait(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end and self.runner.running():
            time.sleep(0.05)
