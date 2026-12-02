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
from .qemu import ADC1_GPIO, ADC2_GPIO, GpioState, QemuRunner

TEXTOS = {
    "led": ("aceso", "apagado"),
    "rele": ("ligado", "desligado"),
    "carga": ("COM–NO fechado", "COM–NC fechado"),
    "sinal": ("nível alto", "nível baixo"),
}


@dataclass
class OutputModel:
    """Periférico comandado por um GPIO: LED, relé, carga num relé, sinal digital."""

    p: Periferico
    ativo: bool = False
    transicoes: int = 0

    def update(self, gpio: GpioState) -> bool:
        level = gpio.level(self.p.gpio)
        driven = gpio.is_output(self.p.gpio)
        if self.p.ativo in ("sempre", "nunca"):  # decidido pelo modelo elétrico
            on = self.p.ativo == "sempre"
        elif self.p.tipo == "sinal":
            on = driven and level == 1
        else:
            on = driven and (level == 1 if self.p.ativo == "alto" else level == 0)
        if on != self.ativo:
            self.ativo = on
            self.transicoes += 1
            return True
        return False

    def card(self) -> dict:
        on_txt, off_txt = TEXTOS.get(self.p.tipo, ("ligado", "desligado"))
        avaria = self.p.detalhes.get("avaria", "")
        return {
            "tipo": self.p.tipo,
            "ref": self.p.ref,
            "gpio": self.p.gpio,
            "local": self.p.local,
            "conector": self.p.conector,
            "detalhes": self.p.detalhes,
            "cor": self.p.detalhes.get("cor", "vermelho"),
            "aceso": self.ativo,
            "transicoes": self.transicoes,
            "texto": "não funciona" if avaria else (on_txt if self.ativo else off_txt),
            "avaria": avaria,
            "modo": self.p.ativo,
            "eletrico": self.p.detalhes.get("eletrico"),
        }


@dataclass
class SupplyModel:
    """Fonte ou bateria externa ligada a um conector."""

    p: Periferico
    ligada: bool = True

    def update(self, gpio: GpioState) -> bool:
        return False

    def card(self) -> dict:
        v = self.p.detalhes.get("tensao_v")
        return {
            "tipo": self.p.tipo,
            "ref": self.p.ref,
            "gpio": -1,
            "local": self.p.local,
            "conector": self.p.conector,
            "detalhes": self.p.detalhes,
            "aceso": self.ligada,
            "texto": f"{v:.1f} V".replace(".", ",") if v is not None else "ligada",
        }


@dataclass
class InputModel:
    """Botão, interruptor ou sinal de entrada (na placa ou ligado a um conector).

    O estado muda na janela e chega ao firmware pelo registo GPIO_IN quando o QEMU
    tem o patch do pcbsim (`pcbsim instalar-qemu --compilar`). O botão de reset
    (pino EN) reinicia o chip.
    """

    p: Periferico
    transicoes: int = 0

    def __post_init__(self):
        d = self.p.detalhes
        self.ativo = bool(d.get("premido")) if self.p.tipo != "entrada" else bool(d.get("nivel"))
        self.tensao = float(d.get("tensao_v", 0.0))  # só para "analogico"

    @property
    def analogico(self) -> bool:
        return self.p.tipo == "analogico"

    def update(self, gpio: GpioState) -> bool:
        return False

    def set(self, valor) -> bool:
        if self.analogico:
            v = max(0.0, min(float(valor), float(self.p.detalhes.get("tensao_max_v", 3.3))))
            if abs(v - self.tensao) < 1e-4:
                return False
            self.tensao = v
            self.p.detalhes["tensao_v"] = round(v, 4)
            self.transicoes += 1
            return True
        if bool(valor) == self.ativo:
            return False
        self.ativo = bool(valor)
        self.transicoes += 1
        if self.p.tipo == "entrada":
            self.p.detalhes["nivel"] = int(self.ativo)
        else:
            self.p.detalhes["premido"] = self.ativo
        return True

    def nivel(self) -> int:
        """Nível no pino do MCU (um botão ativo a nível baixo puxa o pino a 0)."""
        if self.p.tipo == "entrada":
            return int(self.ativo)
        return int(self.ativo) if self.p.ativo == "alto" else int(not self.ativo)

    firmware: bool = False  # o firmware vê esta entrada?

    def card(self) -> dict:
        if self.analogico:
            texto = f"{self.tensao:.2f} V".replace(".", ",")
        elif self.p.tipo == "reset":
            texto = "premido: chip em reset" if self.ativo else "solto"
        elif self.p.tipo == "entrada":
            texto = "nível alto" if self.ativo else "nível baixo"
        elif self.p.tipo == "interruptor":
            texto = "ligado" if self.ativo else "desligado"
        else:
            texto = "premido" if self.ativo else "solto"
        return {
            "tipo": self.p.tipo,
            "ref": self.p.ref,
            "gpio": self.p.gpio,
            "local": self.p.local,
            "conector": self.p.conector,
            "detalhes": self.p.detalhes,
            "aceso": self.ativo,
            "transicoes": self.transicoes,
            "texto": texto if self.p.gpio < 0 or self.analogico else f"{texto} · pino a {self.nivel()}",
            "tensao": self.tensao if self.analogico else None,
            "tensao_max": float(self.p.detalhes.get("tensao_max_v", 3.3)) if self.analogico else None,
            "modo": self.p.ativo,
            "entrada": True,
            "firmware": self.firmware,
            "cor": "vermelho",
        }


ENTRADAS = ("botao", "interruptor", "entrada", "reset", "analogico")


def make_model(p: Periferico):
    if p.tipo in ENTRADAS:
        return InputModel(p)
    if p.detalhes.get("avaria"):  # existe no esquemático, mas o cobre da PCB não o liga
        return OutputModel(p)
    if p.tipo in ("fonte", "bateria"):
        return SupplyModel(p)
    if p.gpio < 0:  # ex.: LED de alimentação, aceso enquanto a placa tem energia
        return OutputModel(p, ativo=p.ativo != "nunca")
    return OutputModel(p, ativo=p.ativo == "sempre")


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
    placa: dict | None = None  # geometria da PCB (kicad_pcb.parse_pcb) para a vista 3D
    nome: str = ""

    def __post_init__(self):
        self.models = [make_model(p) for p in self.ambiente.perifericos]
        if self.ambiente.alimentacao:  # placa sem energia: nada na placa acende
            for m in self.models:
                if isinstance(m, OutputModel):
                    m.ativo = False
        self.serial: list[str] = []
        self._lock = threading.Lock()
        self.runner = QemuRunner(self.flash_image, qemu=self.qemu, on_serial=self._on_serial, on_gpio=self._on_gpio)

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
        if self.ambiente.alimentacao:
            return
        for m in self.models:
            if m.p.gpio == gpio and m.update(state):
                self._emit("periferico", m.card())

    # --- controlo --------------------------------------------------------
    def start(self) -> None:
        if self.ambiente.alimentacao:
            # Na placa real o MCU não arrancava: não há firmware a correr.
            self._emit("sistema", {"estado": "sem alimentação", "motivo": self.ambiente.alimentacao})
            return
        self.runner.niveis_iniciais = self._niveis()
        self.runner.adc_inicial = self._tensoes()
        self.runner.start()
        self._marcar_entradas()
        self._emit("sistema", {"estado": "a correr", "entradas_firmware": self.runner.entradas})

    def _niveis(self) -> dict[int, int]:
        return {m.p.gpio: m.nivel() for m in self.models if isinstance(m, InputModel) and m.p.gpio >= 0 and not m.analogico}

    def _tensoes(self) -> dict[int, float]:
        return {m.p.gpio: m.tensao for m in self.models if isinstance(m, InputModel) and m.p.gpio >= 0 and m.analogico}

    def _marcar_entradas(self) -> None:
        for m in self.models:
            if isinstance(m, InputModel):
                if m.analogico:
                    m.firmware = getattr(self.runner, "adc", False) and m.p.gpio in ADC1_GPIO + ADC2_GPIO
                else:
                    m.firmware = self.runner.entradas and (m.p.gpio >= 0 or m.p.tipo == "reset")

    def stop(self) -> None:
        self.runner.stop()
        self._emit("sistema", {"estado": "parado"})

    def snapshot(self) -> dict:
        with self._lock:
            serial = list(self.serial[-200:])
        return {
            "nome": self.nome,
            "mcu": self.ambiente.mcu.modelo if self.ambiente.mcu else None,
            "mcu_ref": self.ambiente.mcu.ref if self.ambiente.mcu else None,
            "tempo": round(self.runner.elapsed(), 1),
            "a_correr": self.runner.running(),
            "perifericos": [m.card() for m in self.models],
            "avisos": [a.__dict__ for a in self.ambiente.avisos],
            "serie": serial,
            "tem_placa": self.placa is not None,
            "alimentacao": self.ambiente.alimentacao,
            "origem": self.ambiente.origem,
            "entradas_firmware": self.runner.entradas,
        }

    def reconfigurar(self, ambiente: Ambiente) -> None:
        """Troca os periféricos (editados na janela) sem parar o firmware."""
        models = [make_model(p) for p in ambiente.perifericos]
        state = self.runner.tracker.state
        for m in models:
            if isinstance(m, OutputModel):
                if ambiente.alimentacao:
                    m.ativo = False
                elif m.p.gpio >= 0 and m.p.ativo not in ("sempre", "nunca"):
                    m.update(state)
                    m.transicoes = 0
        with self._lock:
            self.ambiente = ambiente
            self.models = models
        self._marcar_entradas()
        if self.runner.running():
            self.runner.set_inputs(self._niveis())
            if getattr(self.runner, "adc", False):
                self.runner.set_adc(self._tensoes())
        self._emit("config", {"perifericos": [m.card() for m in models]})

    def entrada(self, ref: str, valor) -> bool:
        """Carregar num botão / mudar um interruptor na janela."""
        for m in self.models:
            if isinstance(m, InputModel) and m.p.ref == ref:
                if m.set(valor):
                    if self.runner.running() and not self.ambiente.alimentacao:
                        if m.p.tipo == "reset":
                            if m.ativo:  # EN a 0: o chip para e as saídas soltam-se
                                self.runner.hold_reset()
                            else:  # ao largar o botão, o chip volta a arrancar
                                self.runner.reset()
                        elif m.analogico:
                            self.runner.set_adc(self._tensoes())
                        else:
                            self.runner.set_inputs(self._niveis())
                    self._emit("periferico", m.card())
                return True
        return False

    def wait(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end and (self.runner.running() or self.ambiente.alimentacao):
            time.sleep(0.05)
