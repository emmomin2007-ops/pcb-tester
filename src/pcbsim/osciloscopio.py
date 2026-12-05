"""Osciloscópio lógico: o que se passa em cada GPIO ao longo do tempo da simulação.

Guarda os flancos de cada canal (GPIO de saída escritos pelo firmware, entradas
mudadas na janela) com o tempo da simulação (`Simulacao.tempo()`, o virtual do QEMU
no modo por passos). Dá à janela as formas de onda de uma janela de tempo, procura o
trigger (flanco ascendente/descendente) e faz as medições de um osciloscópio:
frequência, período, duty cycle e largura dos impulsos.

A UART não tem o pino no rasto do QEMU: o canal "UART" é sintetizado a partir dos
bytes recebidos (8N1 ao baud do firmware), com o fim do último byte no instante em
que a linha chegou. Vem com a descodificação de cada byte.

Resolução: no modo por passos, os flancos de um passo ficam todos no fim do passo
(o rasto do QEMU não traz o tempo de cada escrita). Diz-se na janela.
"""

from __future__ import annotations

import threading
from bisect import bisect_left, bisect_right
from collections import deque
from dataclasses import dataclass, field

MAX_FLANCOS = 200_000  # por canal
UART = "uart"


@dataclass
class Canal:
    nome: str
    t: deque = field(default_factory=lambda: deque(maxlen=MAX_FLANCOS))  # instante de cada mudança (s)
    v: deque = field(default_factory=lambda: deque(maxlen=MAX_FLANCOS))  # nível depois dela: 0, 1 ou None (alta impedância)
    inicial: int | None = None  # nível antes do primeiro flanco guardado
    bytes_: deque = field(default_factory=lambda: deque(maxlen=20_000))  # UART: (t_inicio, t_fim, byte)

    def nivel_em(self, t: float) -> int | None:
        i = bisect_right(self.t, t) - 1
        if i < 0:
            return self.inicial
        return self.v[i]


@dataclass
class Registo:
    canais: dict[str, Canal] = field(default_factory=dict)
    baud: int = 115200
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def canal(self, nome: str) -> Canal:
        c = self.canais.get(nome)
        if c is None:
            c = self.canais[nome] = Canal(nome)
        return c

    def registar(self, nome: str, nivel: int | None, t: float) -> None:
        with self._lock:
            c = self.canal(nome)
            ultimo = c.v[-1] if c.v else c.inicial
            if nivel == ultimo and (c.t or c.inicial is not None):
                return
            if c.t and t < c.t[-1]:
                t = c.t[-1]  # o tempo nunca anda para trás
            if len(c.t) == c.t.maxlen:  # o mais antigo sai: passa a ser o nível inicial
                c.inicial = c.v[0]
            c.t.append(t)
            c.v.append(nivel)

    def uart(self, dados: bytes, t_fim: float, nome: str = UART) -> None:
        """Bytes recebidos pela UART: sintetiza os bits (8N1) a acabar em t_fim."""
        if not dados:
            return
        bit = 1.0 / self.baud
        t = t_fim - len(dados) * 10 * bit
        with self._lock:
            c = self.canal(nome)
            if c.inicial is None and not c.t:
                c.inicial = 1  # linha em repouso a 1
            if c.t and t < c.t[-1]:
                t = c.t[-1]
            for b in dados:
                bits = [0] + [(b >> i) & 1 for i in range(8)] + [1]  # start, LSB primeiro, stop
                t0 = t
                for x in bits:
                    ultimo = c.v[-1] if c.v else c.inicial
                    if x != ultimo:
                        c.t.append(t)
                        c.v.append(x)
                    t += bit
                c.bytes_.append((t0, t, b))

    # --- leitura --------------------------------------------------------------------
    def forma(self, nome: str, t0: float, t1: float) -> dict:
        """Nível em t0 e os flancos entre t0 e t1 (para desenhar)."""
        with self._lock:
            c = self.canais.get(nome)
            if c is None:
                return {"canal": nome, "inicial": None, "flancos": []}
            i, j = bisect_right(c.t, t0), bisect_right(c.t, t1)
            ts, vs = list(c.t), list(c.v)
            out = {"canal": nome, "inicial": c.nivel_em(t0), "flancos": [[ts[k], vs[k]] for k in range(i, j)]}
            if c.bytes_:
                bs = list(c.bytes_)
                k = bisect_left([b[1] for b in bs], t0)
                out["bytes"] = [[a, b, x] for a, b, x in bs[k:] if a <= t1][:2000]
            return out

    def trigger(self, nome: str, flanco: str = "subida", antes_de: float | None = None, depois_de: float | None = None) -> float | None:
        """Instante do último flanco (subida/descida/qualquer) antes de `antes_de` (e depois de `depois_de`)."""
        with self._lock:
            c = self.canais.get(nome)
            if c is None or not c.t:
                return None
            ts, vs = list(c.t), list(c.v)
        fim = bisect_right(ts, antes_de) if antes_de is not None else len(ts)
        for k in range(fim - 1, -1, -1):
            if depois_de is not None and ts[k] < depois_de:
                break
            antes = vs[k - 1] if k > 0 else c.inicial
            if (flanco in ("subida", "qualquer") and vs[k] == 1 and antes == 0) or (flanco in ("descida", "qualquer") and vs[k] == 0 and antes == 1):
                return ts[k]
        return None

    def medir(self, nome: str, t0: float, t1: float) -> dict:
        """Frequência, período, duty, larguras e número de flancos entre t0 e t1."""
        f = self.forma(nome, t0, t1)
        ts = [t for t, v in f["flancos"] if v in (0, 1)]
        subidas = [t for (t, v), antes in zip(f["flancos"], [f["inicial"]] + [v for _, v in f["flancos"]]) if v == 1 and antes == 0]
        descidas = [t for (t, v), antes in zip(f["flancos"], [f["inicial"]] + [v for _, v in f["flancos"]]) if v == 0 and antes == 1]
        out: dict = {"flancos": len(ts), "subidas": len(subidas), "descidas": len(descidas)}
        if len(subidas) >= 2:
            periodo = (subidas[-1] - subidas[0]) / (len(subidas) - 1)
            out["periodo_s"] = periodo
            out["frequencia_hz"] = 1 / periodo if periodo > 0 else None
        alto = baixo = 0.0
        nivel, t = f["inicial"], t0
        larg_alto, larg_baixo = [], []
        for tf, v in f["flancos"] + [[t1, None]]:
            dur = tf - t
            if nivel == 1:
                alto += dur
                if v is not None and t > t0:
                    larg_alto.append(dur)
            elif nivel == 0:
                baixo += dur
                if v is not None and t > t0:
                    larg_baixo.append(dur)
            nivel, t = v, tf
        if larg_alto and out.get("periodo_s"):
            out["duty"] = min(1.0, (sum(larg_alto) / len(larg_alto)) / out["periodo_s"])  # só com períodos inteiros
        elif alto + baixo > 0:
            out["duty"] = alto / (alto + baixo)  # sinal parado ou um só impulso: fração do tempo a 1
        if larg_alto:
            out["largura_alto_s"] = sum(larg_alto) / len(larg_alto)
        if larg_baixo:
            out["largura_baixo_s"] = sum(larg_baixo) / len(larg_baixo)
        return out

    def ultimo_t(self) -> float:
        with self._lock:
            return max((c.t[-1] for c in self.canais.values() if c.t), default=0.0)


def gpio(g: int) -> str:
    return f"GPIO{g}"


def _num(x, padrao: float, lo: float, hi: float) -> float:
    if isinstance(x, (int, float)) and not isinstance(x, bool):
        return max(lo, min(hi, float(x)))
    return padrao


def pedido(sim, body: dict) -> dict:
    """O pedido da janela (POST /osciloscopio): janela de tempo, trigger e canais.

    body: {"canais": ["GPIO2", "uart"], "janela_s": 0.01, "trigger": {"canal", "flanco", "posicao"},
           "t0": .., "t1": ..}  (t0/t1 só com o osciloscópio parado)
    """
    osc: Registo = sim.osc
    agora = sim.tempo()
    janela = _num(body.get("janela_s"), 0.01, 1e-6, 60.0)
    canais = [str(c) for c in (body.get("canais") or [])][:8]
    trig = body.get("trigger") or {}
    disparo = None
    if isinstance(body.get("t0"), (int, float)) and isinstance(body.get("t1"), (int, float)) and body["t1"] > body["t0"]:
        t0, t1 = float(body["t0"]), float(body["t1"])
    else:
        pos = _num(trig.get("posicao"), 0.5, 0.0, 1.0)  # onde fica o trigger no ecrã (0,5 = ao centro)
        if trig.get("canal"):
            disparo = osc.trigger(str(trig["canal"]), str(trig.get("flanco") or "subida"), antes_de=agora - janela * (1 - pos))
        if disparo is not None:
            t0 = disparo - janela * pos
        else:
            t0 = agora - janela
        t1 = t0 + janela
    out = {"agora": agora, "t0": t0, "t1": t1, "disparo": disparo, "canais": {}}
    for c in canais:
        f = osc.forma(c, t0, t1)
        f["medidas"] = osc.medir(c, t0, t1)
        out["canais"][c] = f
    placa = getattr(sim.ambiente, "dc", None)
    gpios = sorted(placa.gpio_net.items()) if placa is not None else []
    out["disponiveis"] = [{"id": gpio(g), "net": net.lstrip("/")} for g, net in gpios] + [{"id": UART, "net": f"UART0 TX ({osc.baud} baud)"}]
    out["passo_s"] = getattr(sim, "passo_s", None)
    return out
