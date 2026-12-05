"""Gera o .icns do PCBSim.app a partir do logótipo (`src/pcbsim/ui/logotipo.svg`).

    python icone.py <saída.icns>        (precisa do pyobjc e do iconutil)

O SVG é a fonte única do logótipo (regras em `src/pcbsim/ui/icones/LEIA-ME.md`). Aqui só se
percebe o que o logótipo usa: `rect` (com `rx`), `circle`, `path` com M/H/V/L absolutos e um
`linearGradient` vertical de duas paragens. `operacoes()` não precisa do AppKit (testada em
`tests/test_icones.py`); o desenho com o AppKit está em `desenhar()`.
"""

from __future__ import annotations

import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

LOGOTIPO = Path(__file__).resolve().parents[2] / "src" / "pcbsim" / "ui" / "logotipo.svg"
NS = "{http://www.w3.org/2000/svg}"


def _cor(txt: str, opacidade: float = 1.0) -> tuple[float, float, float, float]:
    """'#RRGGBB' -> (r, g, b, a) entre 0 e 1."""
    m = re.fullmatch(r"#([0-9a-fA-F]{6})", txt.strip())
    if not m:
        raise ValueError(f"cor não suportada no logótipo: {txt!r} (usa #RRGGBB)")
    v = int(m.group(1), 16)
    return ((v >> 16 & 255) / 255, (v >> 8 & 255) / 255, (v & 255) / 255, opacidade)


def _caminho(d: str) -> list[tuple[float, float]]:
    """Um `d` só com M/H/V/L absolutos -> lista de pontos."""
    pontos: list[tuple[float, float]] = []
    x = y = 0.0
    for cmd, args in re.findall(r"([MHVLmhvlA-Za-z])([^MHVLmhvlA-Za-z]*)", d):
        nums = [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", args)]
        if cmd in "ML":
            for i in range(0, len(nums), 2):
                x, y = nums[i], nums[i + 1]
                pontos.append((x, y))
        elif cmd == "H":
            for n in nums:
                x = n
                pontos.append((x, y))
        elif cmd == "V":
            for n in nums:
                y = n
                pontos.append((x, y))
        else:
            raise ValueError(f"comando de path não suportado no logótipo: {cmd!r} (usa M/H/V/L absolutos)")
    return pontos


def operacoes(svg: str) -> tuple[float, list[dict]]:
    """Lê o SVG do logótipo: (lado do viewBox, lista de operações de desenho por ordem)."""
    raiz = ET.fromstring(svg)
    vb = [float(n) for n in raiz.get("viewBox", "").split()]
    if len(vb) != 4 or vb[0] or vb[1] or vb[2] != vb[3]:
        raise ValueError("o logótipo tem de ter um viewBox quadrado a começar em 0 0")
    gradientes: dict[str, tuple] = {}
    for g in raiz.iter(f"{NS}linearGradient"):
        paragens = [_cor(p.get("stop-color", "")) for p in g.iter(f"{NS}stop")]
        if len(paragens) != 2 or g.get("x1", "0") != g.get("x2", "0"):
            raise ValueError("só há gradientes verticais de duas paragens")
        gradientes[g.get("id")] = (paragens[0], paragens[1])

    def preenchimento(el) -> dict | None:
        f = el.get("fill", "none")
        if f == "none":
            return None
        m = re.fullmatch(r"url\(#(.+)\)", f)
        if m:
            return {"gradiente": gradientes[m.group(1)]}
        return {"cor": _cor(f, float(el.get("fill-opacity", "1")))}

    ops: list[dict] = []
    for el in raiz.iter():
        tag = el.tag.replace(NS, "")
        if tag == "rect":
            ops.append({"forma": "rect", "x": float(el.get("x", 0)), "y": float(el.get("y", 0)),
                        "w": float(el.get("width")), "h": float(el.get("height")),
                        "rx": float(el.get("rx", 0)), "fill": preenchimento(el)})
        elif tag == "circle":
            ops.append({"forma": "circle", "cx": float(el.get("cx")), "cy": float(el.get("cy")),
                        "r": float(el.get("r")), "fill": preenchimento(el)})
        elif tag == "path":
            if el.get("stroke-linecap") != "round" or el.get("stroke-linejoin") != "round":
                raise ValueError("as pistas do logótipo têm extremidades e cantos redondos")
            ops.append({"forma": "path", "pontos": _caminho(el.get("d", "")),
                        "stroke": _cor(el.get("stroke", "")), "largura": float(el.get("stroke-width", 1)),
                        "fill": preenchimento(el)})
        elif tag in ("g", "svg", "defs", "linearGradient", "stop"):
            if tag == "g" and set(el.attrib) - {"id"}:
                raise ValueError("põe os atributos em cada forma, não no <g>")
        else:
            raise ValueError(f"elemento não suportado no logótipo: <{tag}>")
    return vb[2], ops


def desenhar(lado: int, svg: str | None = None):
    import AppKit
    import Foundation

    tamanho, ops = operacoes(svg if svg is not None else LOGOTIPO.read_text(encoding="utf-8"))
    rep = AppKit.NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
        None, lado, lado, 8, 4, True, False, AppKit.NSDeviceRGBColorSpace, 0, 0
    )
    AppKit.NSGraphicsContext.saveGraphicsState()
    ctx = AppKit.NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep)
    AppKit.NSGraphicsContext.setCurrentContext_(ctx)
    ctx.setShouldAntialias_(True)
    # coordenadas do SVG (y para baixo) -> as do AppKit (y para cima)
    t = AppKit.NSAffineTransform.transform()
    t.translateXBy_yBy_(0, lado)
    t.scaleXBy_yBy_(lado / tamanho, -lado / tamanho)
    t.concat()
    cor = lambda c: AppKit.NSColor.colorWithSRGBRed_green_blue_alpha_(*c)  # noqa: E731

    def encher(caminho, f) -> None:
        if f is None:
            return
        if "gradiente" in f:
            a, b = f["gradiente"]
            # com o eixo y invertido, 90° vai de cima (1.ª paragem) para baixo (2.ª)
            AppKit.NSGradient.alloc().initWithStartingColor_endingColor_(cor(a), cor(b)).drawInBezierPath_angle_(caminho, 90)
        else:
            cor(f["cor"]).setFill()
            caminho.fill()

    for op in ops:
        if op["forma"] == "rect":
            r = Foundation.NSMakeRect(op["x"], op["y"], op["w"], op["h"])
            encher(AppKit.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(r, op["rx"], op["rx"]), op["fill"])
        elif op["forma"] == "circle":
            r = Foundation.NSMakeRect(op["cx"] - op["r"], op["cy"] - op["r"], 2 * op["r"], 2 * op["r"])
            encher(AppKit.NSBezierPath.bezierPathWithOvalInRect_(r), op["fill"])
        else:
            p = AppKit.NSBezierPath.bezierPath()
            (x0, y0), *resto = op["pontos"]
            p.moveToPoint_(Foundation.NSMakePoint(x0, y0))
            for x, y in resto:
                p.lineToPoint_(Foundation.NSMakePoint(x, y))
            p.setLineWidth_(op["largura"])
            p.setLineCapStyle_(AppKit.NSLineCapStyleRound)
            p.setLineJoinStyle_(AppKit.NSLineJoinStyleRound)
            cor(op["stroke"]).setStroke()
            p.stroke()
    AppKit.NSGraphicsContext.restoreGraphicsState()
    return rep


def main() -> None:
    import AppKit

    saida = Path(sys.argv[1])
    svg = LOGOTIPO.read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp) / "icone.iconset"
        d.mkdir()
        for base in (16, 32, 128, 256, 512):
            for escala in (1, 2):
                lado = base * escala
                nome = f"icon_{base}x{base}{'@2x' if escala == 2 else ''}.png"
                png = desenhar(lado, svg).representationUsingType_properties_(AppKit.NSBitmapImageFileTypePNG, {})
                png.writeToFile_atomically_(str(d / nome), True)
        subprocess.run(["iconutil", "-c", "icns", str(d), "-o", str(saida)], check=True)


if __name__ == "__main__":
    main()
