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
from .qemu import GpioState, QemuRunner, adc_gpio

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
    energia: dict = field(default_factory=dict)  # tensão, corrente, carga (energia.Estado.fontes[ref])
    reguladores: list = field(default_factory=list)

    def update(self, gpio: GpioState) -> bool:
        return False

    def card(self) -> dict:
        v = self.p.detalhes.get("tensao_v")
        e = self.energia
        if e:
            texto = f"{e['tensao']:.2f} V · {e['corrente_ma']:.0f} mA"
            if e.get("carga_pct") is not None:
                texto += f" · {e['carga_pct']:.0f} %"
            texto = texto.replace(".", ",")
        else:
            texto = f"{v:.1f} V".replace(".", ",") if v is not None else "ligada"
        return {
            "energia": e,
            "reguladores": self.reguladores,
            "tipo": self.p.tipo,
            "ref": self.p.ref,
            "gpio": -1,
            "local": self.p.local,
            "conector": self.p.conector,
            "detalhes": self.p.detalhes,
            "aceso": self.ligada,
            "texto": texto,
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


@dataclass
class I2cModel:
    """Ecrã OLED ou sensor ligado ao I2C (respondem no firmware pelo QEMU do pcbsim)."""

    p: Periferico
    firmware: bool = False
    estado: dict = field(default_factory=dict)  # ecrã: ligado, invertido, contraste...
    imagem: str = ""  # ecrã: 1024 bytes em hexadecimal (8 páginas x 128 colunas)
    transicoes: int = 0

    def update(self, gpio: GpioState) -> bool:
        return False

    @property
    def ativo(self) -> bool:
        return not self.p.detalhes.get("avaria")

    def set(self, valor) -> bool:
        """Sensor: novo valor medido ({"temperatura_c": .., "humidade": ..})."""
        if self.p.tipo != "sensor" or not isinstance(valor, dict):
            return False
        d, mudou = self.p.detalhes, False
        for k, lim in (("temperatura_c", (-40.0, 125.0)), ("humidade", (0.0, 100.0))):
            if valor.get(k) is not None:
                v = max(lim[0], min(lim[1], float(valor[k])))
                if abs(v - float(d.get(k, 0))) > 1e-6:
                    d[k] = round(v, 3)
                    mudou = True
        self.transicoes += mudou
        return mudou

    def card(self) -> dict:
        d = self.p.detalhes
        avaria = d.get("avaria", "")
        if self.p.tipo == "sensor":
            texto = f"{float(d.get('temperatura_c', 0)):.1f} °C · {float(d.get('humidade', 0)):.0f} %".replace(".", ",")
        else:
            texto = "desligado" if not self.estado.get("ligado") else "ligado"
        return {
            "tipo": self.p.tipo,
            "ref": self.p.ref,
            "gpio": self.p.gpio,
            "local": self.p.local,
            "conector": self.p.conector,
            "detalhes": d,
            "aceso": bool(self.estado.get("ligado")) if self.p.tipo == "ecra" else True,
            "transicoes": self.transicoes,
            "texto": "não responde" if avaria else texto,
            "avaria": avaria,
            "firmware": self.firmware,
            "estado": self.estado,
            "imagem": self.imagem,
            "i2c": True,
        }


def ecra_pixeis(imagem_hex: str, estado: dict | None = None) -> list[list[int]]:
    """Imagem do SSD1306 (páginas de 8 linhas) -> 64 linhas x 128 colunas de 0/1, como se vê no vidro.

    Os módulos habituais montam o vidro de forma que, com remapeamento de segmentos
    (A1) e varrimento invertido (C8), o píxel (0,0) da RAM fica em cima à esquerda; é
    o que as bibliotecas (Adafruit, U8g2) enviam. Sem eles, a imagem sai espelhada.
    """
    estado = estado or {}
    ram = bytes.fromhex(imagem_hex) if imagem_hex else bytes(1024)
    inv, tudo, ini = estado.get("invertido", 0), estado.get("tudo_aceso", 0), estado.get("linha_ini", 0)
    vx, vy = estado.get("virado_x", 1), estado.get("virado_y", 1)
    linhas = []
    for y in range(64):
        ry = (y + ini) % 64
        pg, bit = divmod(ry, 8)
        lin = [(1 if tudo else (ram[pg * 128 + x] >> bit) & 1) ^ inv for x in range(128)]
        linhas.append(lin if vx else lin[::-1])
    return linhas if vy else linhas[::-1]


def ecra_texto(imagem_hex: str, estado: dict | None = None) -> str:
    """O ecrã em texto (2 linhas de píxeis por carácter), para o terminal."""
    if estado and not estado.get("ligado"):
        return "(ecrã desligado)"
    px = ecra_pixeis(imagem_hex, estado)
    car = {(0, 0): " ", (1, 0): "▀", (0, 1): "▄", (1, 1): "█"}
    return "\n".join("".join(car[(a, b)] for a, b in zip(px[y], px[y + 1])).rstrip() for y in range(0, 64, 2))


ENTRADAS = ("botao", "interruptor", "entrada", "reset", "analogico")
I2C = ("ecra", "sensor")


def make_model(p: Periferico):
    if p.tipo in I2C:
        return I2cModel(p)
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
        self.energia = None  # último energia.Estado
        self._brownout = False
        self.houve_brownout = False
        familia = self.ambiente.mcu.familia if self.ambiente.mcu else "esp32"
        self.runner = QemuRunner(self.flash_image, qemu=self.qemu, on_serial=self._on_serial, on_gpio=self._on_gpio, familia=familia)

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
        self.runner.i2c_inicial = self._i2c()
        self.runner.start()
        self._marcar_entradas()
        if any(isinstance(m, I2cModel) and m.p.tipo == "ecra" for m in self.models) and self.runner.i2c:
            threading.Thread(target=self._ver_ecra, daemon=True).start()
        if getattr(self.ambiente, "energia", None) is not None and self.ambiente.energia.fontes:
            threading.Thread(target=self._ver_energia, daemon=True).start()
        self._emit("sistema", {"estado": "a correr", "entradas_firmware": self.runner.entradas})

    def _niveis(self) -> dict[int, int]:
        return {m.p.gpio: m.nivel() for m in self.models if isinstance(m, InputModel) and m.p.gpio >= 0 and not m.analogico}

    def _tensoes(self) -> dict[int, float]:
        """Tensão no pino do MCU: a do conector vezes o divisor da placa, se houver
        (com o pino limitado a 3,6 V, como pelos díodos de proteção)."""
        out = {}
        for m in self.models:
            if isinstance(m, InputModel) and m.p.gpio >= 0 and m.analogico:
                out[m.p.gpio] = min(m.tensao * float(m.p.detalhes.get("divisor", 1.0)), 3.6)
        return out

    def _i2c(self) -> dict[str, dict]:
        """O QEMU tem um ecrã e um sensor no I2C0: ativa os que a placa tem."""
        out: dict[str, dict] = {t: {"ativo": False} for t in I2C}
        for m in self.models:
            if isinstance(m, I2cModel) and m.ativo and not out[m.p.tipo]["ativo"]:
                d = m.p.detalhes
                out[m.p.tipo] = {"ativo": True, "endereco": d.get("endereco")}
                if m.p.tipo == "sensor":
                    out["sensor"].update(temperatura_c=d.get("temperatura_c"), humidade=d.get("humidade"))
        return out

    def _ver_ecra(self) -> None:
        """Lê a imagem do ecrã ~15 vezes por segundo e manda-a à janela quando muda."""
        versao = -1
        while self.runner.running():
            m = next((m for m in self.models if isinstance(m, I2cModel) and m.p.tipo == "ecra" and m.ativo), None)
            try:
                r = self.runner.ler_ecra(versao) if m else None
            except Exception:  # o QEMU a fechar
                r = None
            if r and m:
                estado, img = r
                if img is not None or estado != m.estado:
                    versao = estado["versao"]
                    m.transicoes += bool(estado.get("ligado")) != bool(m.estado.get("ligado"))
                    m.estado = estado
                    if img is not None:
                        m.imagem = img.hex()
                    self._emit("periferico", m.card())
            time.sleep(1 / 15)

    def niveis_gpio(self) -> dict[int, str]:
        """Nível de cada GPIO como o modelo de energia o quer: "0", "1" ou "z" (entrada)."""
        st = self.runner.tracker.state
        en = self.ambiente.energia
        return {g: (str(st.level(g)) if st.is_output(g) else "z") for g in (en.consumo_gpio if en else {})}

    def passo_energia(self, dt: float) -> None:
        """Atualiza correntes, tensões e baterias; brownout se o MCU ficar sem tensão."""
        en = getattr(self.ambiente, "energia", None)
        if en is None:
            return
        est = en.passo(self.niveis_gpio(), dt)
        self.energia = est
        regs = list(est.reguladores.items())
        for m in self.models:
            if isinstance(m, SupplyModel) and m.p.ref in est.fontes:
                antes = (m.card()["texto"], len(m.reguladores))
                m.energia = est.fontes[m.p.ref]
                m.reguladores = [{"ref": r, **d} for r, d in regs]
                if (m.card()["texto"], len(m.reguladores)) != antes:
                    self._emit("periferico", m.card())
        if est.brownout and not self._brownout:
            self._brownout = True
            self.houve_brownout = True
            en.em_reset = True
            if self.runner.running():
                self.runner.hold_reset()
            self._emit("sistema", {"estado": "brownout", "motivo": est.avisos[-1] if est.avisos else ""})
        elif self._brownout and en.passo(self.niveis_gpio()).mcu_v >= en.mcu_v_min:
            # Em reset o chip gasta pouco e a tensão sobe: só volta a arrancar se aguentar a correr.
            en.em_reset = False
            if en.passo(self.niveis_gpio()).brownout:
                en.em_reset = True
                return
            self._brownout = False
            if self.runner.running():
                self.runner.reset()
            self._emit("sistema", {"estado": "a correr"})

    def _ver_energia(self) -> None:
        antes = time.monotonic()
        while self.runner.running():
            time.sleep(0.25)
            agora = time.monotonic()
            try:
                self.passo_energia(agora - antes)
            except Exception:  # noqa: BLE001 — a energia é informativa: nunca para a simulação
                pass
            antes = agora

    def _marcar_entradas(self) -> None:
        for m in self.models:
            if isinstance(m, I2cModel):
                m.firmware = bool(getattr(self.runner, "i2c", False)) and m.ativo
            if isinstance(m, InputModel):
                if m.analogico:
                    m.firmware = getattr(self.runner, "adc", False) and m.p.gpio in sum(adc_gpio(getattr(self.runner, "familia", "esp32")), ())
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
            "energia": self.energia.para_dict() if self.energia is not None else None,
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
            if getattr(self.runner, "i2c", False):
                for tipo, cfg in self._i2c().items():
                    self.runner.set_i2c(tipo, **cfg)
        self._emit("config", {"perifericos": [m.card() for m in models]})

    def entrada(self, ref: str, valor) -> bool:
        """Carregar num botão / mudar um interruptor na janela."""
        for m in self.models:
            if isinstance(m, SupplyModel) and m.p.ref == ref and isinstance(valor, dict):
                en = getattr(self.ambiente, "energia", None)
                f = next((f for f in (en.fontes if en else []) if f.ref == ref), None)
                if f is None:
                    return False
                if valor.get("carga_pct") is not None and f.tipo == "bateria":
                    f.carga_pct = max(0.0, min(100.0, float(valor["carga_pct"])))
                    m.p.detalhes["carga_pct"] = round(f.carga_pct, 2)
                if valor.get("acelerar") is not None:
                    en.acelerar = max(1.0, float(valor["acelerar"]))
                self.passo_energia(0)
                self._emit("periferico", m.card())
                return True
            if isinstance(m, I2cModel) and m.p.ref == ref:
                if m.set(valor):
                    if self.runner.running() and m.ativo:
                        d = m.p.detalhes
                        self.runner.set_i2c("sensor", temperatura_c=d.get("temperatura_c"), humidade=d.get("humidade"))
                    self._emit("periferico", m.card())
                return True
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
