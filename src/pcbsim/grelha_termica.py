"""Grelha térmica da placa: condução no cobre e no FR4, convecção para o ar.

A câmara térmica (`termica.py`) dá a temperatura de cada peça por T = T_amb + P·θJA, como
se estivesse sozinha. Aqui junta-se o que as outras peças aquecem: a placa é uma grelha 2D
de células quadradas; cada célula tem a condutância no plano do FR4 e do cobre que lá
está (fração coberta, por camada, com a espessura do stackup) e perde calor para o ar
pelas duas faces. A potência de cada peça entra nas células dos seus pads.

Regime permanente, linear: G·ΔT = P. Com a sobreposição, a temperatura de uma peça é

    T = T_amb + P·θJA + (ΔT_placa nos pads − P·R_própria)

onde ΔT_placa vem da grelha com todas as peças e R_própria é o aquecimento dos pads por
1 W da própria peça (o θJA já conta o espalhamento da própria peça numa placa de teste,
por isso só se soma o que vem das outras).

Suposições (ver `docs/planos/2026-12-04-plano-stm32-instrumentos-termica.md`):
- temperatura igual em toda a espessura da placa (sem gradiente entre camadas);
- toda a potência entra na placa (pessimista: parte sai pelo corpo da peça para o ar);
- h = H_CONV por face, constante (convecção natural + radiação), ar parado a T_amb;
- k do FR4 no plano K_FR4; cobre K_CU; sem furos nem vias na condução.
"""

from __future__ import annotations

import math
import threading
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from . import sexpr as sx

K_CU = 385.0  # W/(m·K), cobre
K_FR4 = 0.81  # W/(m·K), FR4 no plano (valor típico; atravessando ~0,29)
H_CONV = 10.0  # W/(m²·K) por face: convecção natural + radiação (típico 5–15, suposição)
T_CU_MM = 0.035  # 1 oz, quando o stackup não diz
CELULAS_MAX = 12_000  # o gradiente conjugado custa ~células^1,5
SUB = 4  # amostras por lado de cada célula (pistas finas e pads pequenos)
PASSO_MIN_MM = 0.5
TOL = 1e-6  # resíduo relativo do gradiente conjugado (erro ~1e-5 do ΔT máximo)
_cache: dict[str, Grelha] = {}
_cache_lock = threading.Lock()


def _scanline(mask: np.ndarray, pts, x0: float, y0: float, s: float, valor: bool = True) -> None:
    """Preenche no `mask` (linhas = y) as amostras dentro do polígono (regra par-ímpar)."""
    p = np.asarray(pts, dtype=float)
    if len(p) < 3:
        return
    if np.allclose(p[0], p[-1]):
        p = p[:-1]
    x1, y1 = p[:, 0], p[:, 1]
    x2, y2 = np.roll(x1, -1), np.roll(y1, -1)
    ny, nx = mask.shape
    r0 = max(0, int(math.floor((y1.min() - y0) / s - 0.5)))
    r1 = min(ny - 1, int(math.ceil((y1.max() - y0) / s - 0.5)))
    for r in range(r0, r1 + 1):
        yc = y0 + (r + 0.5) * s
        c = (y1 > yc) != (y2 > yc)
        if not c.any():
            continue
        xs = np.sort(x1[c] + (yc - y1[c]) * (x2[c] - x1[c]) / (y2[c] - y1[c]))
        for a, b in zip(xs[0::2], xs[1::2]):
            ca = max(0, int(math.ceil((a - x0) / s - 0.5)))
            cb = min(nx - 1, int(math.floor((b - x0) / s - 0.5)))
            if cb >= ca:
                mask[r, ca : cb + 1] = valor


def _capsula(mask: np.ndarray, seg, raio: float, x0: float, y0: float, s: float) -> None:
    ax, ay, bx, by = seg
    ny, nx = mask.shape
    c0 = max(0, int(math.floor((min(ax, bx) - raio - x0) / s - 0.5)))
    c1 = min(nx - 1, int(math.ceil((max(ax, bx) + raio - x0) / s - 0.5)))
    r0 = max(0, int(math.floor((min(ay, by) - raio - y0) / s - 0.5)))
    r1 = min(ny - 1, int(math.ceil((max(ay, by) + raio - y0) / s - 0.5)))
    if c1 < c0 or r1 < r0:
        return
    xs = x0 + (np.arange(c0, c1 + 1) + 0.5) * s
    ys = y0 + (np.arange(r0, r1 + 1) + 0.5) * s
    X, Y = np.meshgrid(xs, ys)
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    t = np.clip(((X - ax) * dx + (Y - ay) * dy) / L2, 0, 1) if L2 > 0 else 0.0
    d2 = (X - ax - t * dx) ** 2 + (Y - ay - t * dy) ** 2
    mask[r0 : r1 + 1, c0 : c1 + 1] |= d2 <= raio * raio


def _formas(mask, formas, x0, y0, s) -> None:
    from .cobre import Cap, Poly

    for f in formas:
        if isinstance(f, Cap):
            _capsula(mask, f.seg, f.r, x0, y0, s)
        elif isinstance(f, Poly):
            _scanline(mask, f.pts, x0, y0, s)


def espessuras_cobre(root) -> dict[str, float]:
    """mm de cada camada de cobre, do stackup do .kicad_pcb (vazio se não houver)."""
    out: dict[str, float] = {}
    setup = sx.child(root, "setup")
    st = sx.child(setup, "stackup") if setup is not None else None
    for lay in sx.children(st, "layer") if st is not None else []:
        if len(lay) > 1 and sx.value(lay, "type") == "copper":
            try:
                out[lay[1]] = float(sx.value(lay, "thickness", str(T_CU_MM)))
            except ValueError:
                out[lay[1]] = T_CU_MM
    return out


class _Nivel:
    """Um nível da multigrelha: condutâncias de uma grelha (ny, nx) e o operador G·T."""

    def __init__(self, gx: np.ndarray, gy: np.ndarray, g_ar: np.ndarray):
        self.gx, self.gy, self.g_ar = gx, gy, g_ar
        self.ny, self.nx = g_ar.shape
        d = g_ar.copy()
        d[:, :-1] += gx
        d[:, 1:] += gx
        d[:-1, :] += gy
        d[1:, :] += gy
        self.vazio = d <= 0  # fora da placa: T = 0 (sem fonte e sem ligações)
        d[self.vazio] = 1.0
        self.diag = d
        self.seguinte: _Nivel | None = None
        self.inversa: np.ndarray | None = None
        if self.ny * self.nx <= 400 or min(self.ny, self.nx) < 4:
            self.inversa = np.linalg.inv(self._densa())
        else:
            self.seguinte = self._agregar()

    def aplicar(self, t: np.ndarray) -> np.ndarray:
        y = self.diag * t
        y[:, :-1] -= self.gx * t[:, 1:]
        y[:, 1:] -= self.gx * t[:, :-1]
        y[:-1, :] -= self.gy * t[1:, :]
        y[1:, :] -= self.gy * t[:-1, :]
        return y

    def _densa(self) -> np.ndarray:
        n = self.ny * self.nx
        a = np.diag(self.diag.reshape(-1))
        idx = np.arange(n).reshape(self.ny, self.nx)
        for i, j, g in ((idx[:, :-1], idx[:, 1:], self.gx), (idx[:-1, :], idx[1:, :], self.gy)):
            a[i.reshape(-1), j.reshape(-1)] -= g.reshape(-1)
            a[j.reshape(-1), i.reshape(-1)] -= g.reshape(-1)
        return a

    def _agregar(self) -> _Nivel:
        """Grelha com células 2×2 (Galerkin com interpolação constante: as condutâncias
        entre agregados somam-se, as de dentro de um agregado desaparecem)."""
        ny2, nx2 = (self.ny + 1) // 2, (self.nx + 1) // 2
        ar = np.zeros((2 * ny2, 2 * nx2))
        ar[: self.ny, : self.nx] = self.g_ar
        gx = np.zeros((2 * ny2, 2 * nx2 - 1))
        gx[: self.ny, : self.nx - 1] = self.gx
        gy = np.zeros((2 * ny2 - 1, 2 * nx2))
        gy[: self.ny - 1, : self.nx] = self.gy
        ar_c = ar.reshape(ny2, 2, nx2, 2).sum(axis=(1, 3))
        gx_c = gx[:, 1::2].reshape(ny2, 2, nx2 - 1).sum(axis=1)  # colunas 2I+1 → 2I+2
        gy_c = gy[1::2, :].reshape(ny2 - 1, nx2, 2).sum(axis=2)  # linhas 2J+1 → 2J+2
        return _Nivel(gx_c, gy_c, ar_c)

    def _restringir(self, r: np.ndarray) -> np.ndarray:
        ny2, nx2 = (self.ny + 1) // 2, (self.nx + 1) // 2
        z = np.zeros((2 * ny2, 2 * nx2))
        z[: self.ny, : self.nx] = r
        return z.reshape(ny2, 2, nx2, 2).sum(axis=(1, 3))

    def _prolongar(self, e: np.ndarray) -> np.ndarray:
        return np.repeat(np.repeat(e, 2, axis=0), 2, axis=1)[: self.ny, : self.nx]

    def ciclo_v(self, b: np.ndarray, suavizar: int = 2, w: float = 0.7) -> np.ndarray:
        """Aproximação de G⁻¹·b (pré-condicionador simétrico para o gradiente conjugado)."""
        if self.inversa is not None:
            return (self.inversa @ b.reshape(-1)).reshape(b.shape)
        x = w * b / self.diag
        for _ in range(suavizar - 1):
            x += w * (b - self.aplicar(x)) / self.diag
        x += self._prolongar(self.seguinte.ciclo_v(self._restringir(b - self.aplicar(x)), suavizar, w))
        for _ in range(suavizar):
            x += w * (b - self.aplicar(x)) / self.diag
        x[self.vazio] = 0.0
        return x


@dataclass
class Grelha:
    x0: float
    y0: float
    h: float  # mm
    nx: int
    ny: int
    dentro: np.ndarray  # bool (ny, nx)
    gx: np.ndarray  # W/K entre (j, i) e (j, i+1), forma (ny, nx-1)
    gy: np.ndarray  # W/K entre (j, i) e (j+1, i), forma (ny-1, nx)
    g_ar: np.ndarray  # W/K para o ar, por célula
    pads: dict[str, tuple[np.ndarray, np.ndarray]]  # ref -> (índices planos, pesos que somam 1)
    cobre: dict[str, float] = field(default_factory=dict)  # camada -> fração da placa coberta
    notas: list[str] = field(default_factory=list)
    _diag: np.ndarray | None = None
    _mg: _Nivel | None = None
    _ultimo: np.ndarray | None = None
    _r_propria: dict[str, float] = field(default_factory=dict)
    _sol: tuple | None = None
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def __post_init__(self):
        self._mg = _Nivel(self.gx, self.gy, self.g_ar)
        self._diag = self._mg.diag

    # A grelha só depende do ficheiro: as cópias do ambiente (janela) partilham-na.
    def __deepcopy__(self, memo):
        return self

    def __copy__(self):
        return self

    def __getstate__(self):
        d = dict(self.__dict__)
        d["_lock"] = None
        d["_sol"] = None
        return d

    def __setstate__(self, d):
        self.__dict__.update(d)
        self._lock = threading.Lock()

    # --- operador G·T ---------------------------------------------------------------

    def _aplicar(self, t: np.ndarray) -> np.ndarray:
        return self._mg.aplicar(t)

    def _resolver(self, q: np.ndarray, x: np.ndarray | None = None) -> np.ndarray:
        """Gradiente conjugado com um ciclo V de multigrelha por agregação como pré-condicionador
        (G é simétrica e definida positiva)."""
        x = np.zeros_like(q) if x is None else x.copy()
        r = q - self._aplicar(x)
        nq = float(np.linalg.norm(q)) or 1.0
        z = self._mg.ciclo_v(r)
        p = z.copy()
        rz = float(np.vdot(r, z))
        for _ in range(20 * (self.nx + self.ny) + 200):
            if math.sqrt(float(np.vdot(r, r))) <= TOL * nq:
                break
            ap = self._aplicar(p)
            a = rz / float(np.vdot(p, ap))
            x += a * p
            r -= a * ap
            z = self._mg.ciclo_v(r)
            rz2 = float(np.vdot(r, z))
            p = z + (rz2 / rz) * p
            rz = rz2
        return x

    def _fontes(self, potencias: dict[str, float]) -> np.ndarray:
        q = np.zeros((self.ny, self.nx))
        flat = q.reshape(-1)
        for ref, p in potencias.items():
            if p and ref in self.pads:
                idx, w = self.pads[ref]
                np.add.at(flat, idx, p * w)
        return q

    def _media(self, campo: np.ndarray, ref: str) -> float:
        idx, w = self.pads[ref]
        return float(np.dot(campo.reshape(-1)[idx], w))

    def r_propria(self, ref: str) -> float:
        """K/W: aquecimento médio dos pads da peça por 1 W dela própria (guardado)."""
        if ref not in self._r_propria:
            self._r_propria[ref] = self._media(self._resolver(self._fontes({ref: 1.0})), ref)
        return self._r_propria[ref]

    def resolver(self, potencias: dict[str, float]) -> Solucao:
        """ΔT da placa (sobre o ambiente) com estas potências (W por referência)."""
        chave = tuple(sorted((r, round(p, 4)) for r, p in potencias.items() if p and r in self.pads))
        with self._lock:
            if self._sol is not None and self._sol[0] == chave:
                return self._sol[1]
            q = self._fontes(potencias)
            campo = self._resolver(q, self._ultimo) if q.any() else np.zeros_like(q)
            self._ultimo = campo
            placa = {r: self._media(campo, r) for r in self.pads}
            outros = {}
            for r, p in potencias.items():
                if r in self.pads:
                    outros[r] = max(0.0, placa[r] - (p * self.r_propria(r) if p else 0.0))
            sol = Solucao(self, campo, placa, outros)
            self._sol = (chave, sol)
            return sol


@dataclass
class Solucao:
    grelha: Grelha
    campo: np.ndarray  # ΔT (K) por célula
    placa: dict[str, float]  # ref -> ΔT médio da placa nos pads (todas as peças)
    outros: dict[str, float]  # ref -> ΔT nos pads vindo só das outras peças

    def mapa(self, t_ambiente: float) -> dict:
        """Para a janela: temperatura de cada célula (°C, 0,1), `null` fora da placa."""
        g = self.grelha
        t = np.round(self.campo + t_ambiente, 1)
        linhas = [[(float(v) if dentro else None) for v, dentro in zip(lt, ld)] for lt, ld in zip(t, g.dentro)]
        dentro = t[g.dentro]
        return {
            "x0": g.x0,
            "y0": g.y0,
            "h": g.h,
            "nx": g.nx,
            "ny": g.ny,
            "t": linhas,
            "min_c": float(dentro.min()) if dentro.size else t_ambiente,
            "max_c": float(dentro.max()) if dentro.size else t_ambiente,
        }


def construir(pcb: str | Path, h_conv: float = H_CONV, passo_mm: float | None = None) -> Grelha:
    """Grelha da placa a partir do .kicad_pcb (contorno, cobre de todas as camadas, pads)."""
    from . import cobre, kicad_pcb

    pcb = Path(pcb)
    info = kicad_pcb.parse_pcb(pcb)
    root = sx.parse(pcb.read_text(encoding="utf-8"))
    itens, _ = cobre.read_copper(pcb)
    esp_cu = espessuras_cobre(root)
    camadas = cobre._copper_order(root)
    t_total = float(info.get("espessura") or 1.6)
    t_fr4 = max(0.1, t_total - sum(esp_cu.get(c, T_CU_MM) for c in camadas))

    xa, ya, xb, yb = info["limites"]
    area = max((xb - xa) * (yb - ya), 1.0)
    h = passo_mm or max(PASSO_MIN_MM, math.sqrt(area / CELULAS_MAX))
    nx, ny = max(1, math.ceil((xb - xa) / h)), max(1, math.ceil((yb - ya) / h))
    x0, y0 = xa, ya
    s = h / SUB
    fino = (SUB * ny, SUB * nx)

    def blocos(m: np.ndarray) -> np.ndarray:
        return m.reshape(ny, SUB, nx, SUB).mean(axis=(1, 3))

    placa = np.zeros(fino, dtype=bool)
    _scanline(placa, info["contorno"], x0, y0, s)
    for rec in info.get("recortes") or []:
        _scanline(placa, rec, x0, y0, s, valor=False)
    frac_placa = blocos(placa)
    dentro = frac_placa > 0

    # Condutância de folha (W/K) de cada célula: FR4 + cobre de cada camada.
    k_folha = K_FR4 * t_fr4 * 1e-3 * frac_placa
    fr_cobre: dict[str, float] = {}
    por_camada: dict[str, np.ndarray] = {}
    for it in itens:
        for cam in it.camadas:
            m = por_camada.get(cam)
            if m is None:
                m = por_camada[cam] = np.zeros(fino, dtype=bool)
            _formas(m, it.formas, x0, y0, s)
    for cam, m in por_camada.items():
        m &= placa
        f = blocos(m)
        k_folha = k_folha + K_CU * esp_cu.get(cam, T_CU_MM) * 1e-3 * f
        fr_cobre[cam] = round(float(f[dentro].mean()) if dentro.any() else 0.0, 3)

    def harm(a, b):
        with np.errstate(divide="ignore", invalid="ignore"):
            return np.where((a > 0) & (b > 0), 2 * a * b / (a + b), 0.0)

    gx = harm(k_folha[:, :-1], k_folha[:, 1:])
    gy = harm(k_folha[:-1, :], k_folha[1:, :])
    g_ar = 2 * h_conv * (h * 1e-3) ** 2 * frac_placa

    # Pads de cada peça: células e peso pela área de cobre do pad.
    pads: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    por_ref: dict[str, np.ndarray] = {}
    for it in itens:
        if it.tipo == "pad" and it.ref:
            m = por_ref.get(it.ref)
            if m is None:
                m = por_ref[it.ref] = np.zeros(fino, dtype=bool)
            _formas(m, it.formas, x0, y0, s)
    for ref, m in por_ref.items():
        w = blocos(m & placa).reshape(-1)
        idx = np.nonzero(w)[0]
        if idx.size:
            pads[ref] = (idx, w[idx] / w[idx].sum())
    for fp in info["componentes"]:  # peças sem pads de cobre: o centro do footprint
        ref = fp.get("ref")
        if ref and ref not in pads:
            i, j = int((fp["x"] - x0) / h), int((fp["y"] - y0) / h)
            if 0 <= i < nx and 0 <= j < ny and dentro[j, i]:
                pads[ref] = (np.array([j * nx + i]), np.array([1.0]))

    notas = []
    if not esp_cu:
        notas.append(f"Sem stackup no .kicad_pcb: cobre com {str(T_CU_MM).replace('.', ',')} mm em todas as camadas.")
    return Grelha(x0, y0, h, nx, ny, dentro, gx, gy, g_ar, pads, fr_cobre, notas)


def para(pcb: str | Path | None) -> Grelha | None:
    """A grelha da placa, guardada pelo conteúdo do ficheiro (até 8 placas); None sem .kicad_pcb."""
    import hashlib

    if pcb is None:
        return None
    try:
        chave = hashlib.sha1(Path(pcb).read_bytes()).hexdigest()
    except OSError:
        return None
    with _cache_lock:
        g = _cache.pop(chave, None)
        if g is None:
            g = construir(pcb)
        _cache[chave] = g  # no fim: a mais recente
        while len(_cache) > 8:
            _cache.pop(next(iter(_cache)))
        return g
