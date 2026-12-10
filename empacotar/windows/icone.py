"""Gera o .ico do PCBSim para o Windows a partir do logótipo (`src/pcbsim/ui/logotipo.svg`).

    python icone.py <saída.ico>        (precisa do Pillow)

O SVG é a fonte única do logótipo. Quem o lê é o `operacoes()` do `empacotar/mac/icone.py`
(rect com rx, circle, path com M/H/V/L e um gradiente vertical); aqui só muda quem desenha:
o Pillow em vez do AppKit. Cada tamanho desenha-se quatro vezes maior e reduz-se, para as
arestas ficarem suaves.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

AQUI = Path(__file__).resolve().parent
TAMANHOS = (16, 20, 24, 32, 40, 48, 64, 128, 256)  # os que o Windows usa (listas, barra de tarefas, Explorador)


def _icone_mac():
    spec = importlib.util.spec_from_file_location("icone_mac", AQUI.parent / "mac" / "icone.py")
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def desenhar(lado: int, svg: str | None = None):
    """O logótipo num quadrado de `lado` píxeis (imagem RGBA do Pillow)."""
    from PIL import Image, ImageDraw

    mac = _icone_mac()
    tamanho, ops = mac.operacoes(svg if svg is not None else mac.LOGOTIPO.read_text(encoding="utf-8"))
    grande = lado * 4
    e = grande / tamanho  # do viewBox do SVG para píxeis
    cor = lambda c: tuple(round(v * 255) for v in c)  # noqa: E731
    imagem = Image.new("RGBA", (grande, grande), (0, 0, 0, 0))

    def por_cima(forma, f) -> None:
        """Pinta a forma (uma máscara) com o enchimento, por cima do que já lá está."""
        nonlocal imagem
        if f is None:
            return
        if "gradiente" in f:
            a, b = (cor(c) for c in f["gradiente"])
            caixa = forma.getbbox() or (0, 0, grande, grande)
            altura = max(caixa[3] - caixa[1] - 1, 1)
            tinta = Image.new("RGBA", (grande, grande))
            linhas = ImageDraw.Draw(tinta)
            for y in range(caixa[1], caixa[3]):
                t = (y - caixa[1]) / altura
                linhas.line([(0, y), (grande, y)], fill=tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(4)))
        else:
            c = cor(f["cor"])
            tinta = Image.new("RGBA", (grande, grande), c[:3] + (255,))
            forma = forma.point(lambda v: v * c[3] // 255)
        tinta.putalpha(forma)
        imagem = Image.alpha_composite(imagem, tinta)

    for op in ops:
        forma = Image.new("L", (grande, grande), 0)
        d = ImageDraw.Draw(forma)
        if op["forma"] == "rect":
            d.rounded_rectangle([op["x"] * e, op["y"] * e, (op["x"] + op["w"]) * e, (op["y"] + op["h"]) * e], radius=op["rx"] * e, fill=255)
            por_cima(forma, op["fill"])
        elif op["forma"] == "circle":
            d.ellipse([(op["cx"] - op["r"]) * e, (op["cy"] - op["r"]) * e, (op["cx"] + op["r"]) * e, (op["cy"] + op["r"]) * e], fill=255)
            por_cima(forma, op["fill"])
        else:  # uma pista: segmentos com as pontas e os cantos redondos
            raio = op["largura"] * e / 2
            pontos = [(x * e, y * e) for x, y in op["pontos"]]
            d.line(pontos, fill=255, width=round(op["largura"] * e))
            for x, y in pontos:
                d.ellipse([x - raio, y - raio, x + raio, y + raio], fill=255)
            por_cima(forma, {"cor": op["stroke"]})
    return imagem.resize((lado, lado), Image.LANCZOS)


def main() -> None:
    saida = Path(sys.argv[1])
    mac = _icone_mac()
    svg = mac.LOGOTIPO.read_text(encoding="utf-8")
    imagens = [desenhar(lado, svg) for lado in sorted(TAMANHOS, reverse=True)]
    # bitmap_format="bmp": o formato que todos os programas do Windows leem (os PNG pequenos, nem todos).
    imagens[0].save(saida, format="ICO", sizes=[(i.width, i.height) for i in imagens], append_images=imagens[1:], bitmap_format="bmp")


if __name__ == "__main__":
    main()
