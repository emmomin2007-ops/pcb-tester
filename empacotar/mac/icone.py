"""Desenha o ícone do PCBSim.app (uma placa verde com um chip) e gera o .icns.

    python icone.py <saída.icns>        (precisa do pyobjc e do iconutil)
"""

import subprocess
import sys
import tempfile
from pathlib import Path

import AppKit
import Foundation


def desenhar(lado: int) -> AppKit.NSBitmapImageRep:
    rep = AppKit.NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
        None, lado, lado, 8, 4, True, False, AppKit.NSDeviceRGBColorSpace, 0, 0
    )
    AppKit.NSGraphicsContext.saveGraphicsState()
    AppKit.NSGraphicsContext.setCurrentContext_(AppKit.NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep))
    s = lado / 1024.0
    R = lambda x, y, w, h: Foundation.NSMakeRect(x * s, y * s, w * s, h * s)  # noqa: E731
    cor = lambda r, g, b, a=1.0: AppKit.NSColor.colorWithSRGBRed_green_blue_alpha_(r / 255, g / 255, b / 255, a)  # noqa: E731

    # placa
    cor(18, 96, 58).setFill()
    AppKit.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(R(100, 100, 824, 824), 180 * s, 180 * s).fill()
    cor(26, 128, 76).setFill()
    AppKit.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(R(130, 130, 764, 764), 155 * s, 155 * s).fill()
    # pistas
    cor(222, 178, 82).setStroke()
    for y in (300, 420, 604, 724):
        p = AppKit.NSBezierPath.bezierPath()
        p.setLineWidth_(26 * s)
        p.setLineCapStyle_(AppKit.NSLineCapStyleRound)
        p.moveToPoint_(Foundation.NSMakePoint(190 * s, y * s))
        p.lineToPoint_(Foundation.NSMakePoint(834 * s, y * s))
        p.stroke()
    cor(222, 178, 82).setFill()
    for x, y in ((190, 300), (834, 420), (190, 604), (834, 724)):
        AppKit.NSBezierPath.bezierPathWithOvalInRect_(R(x - 34, y - 34, 68, 68)).fill()
    # chip
    cor(200, 200, 205).setFill()
    for i in range(5):
        AppKit.NSBezierPath.bezierPathWithRect_(R(352 + i * 70, 262, 30, 500)).fill()
        AppKit.NSBezierPath.bezierPathWithRect_(R(262, 352 + i * 70, 500, 30)).fill()
    cor(30, 31, 36).setFill()
    AppKit.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(R(312, 312, 400, 400), 36 * s, 36 * s).fill()
    attrs = {
        AppKit.NSFontAttributeName: AppKit.NSFont.systemFontOfSize_weight_(118 * s, AppKit.NSFontWeightHeavy),
        AppKit.NSForegroundColorAttributeName: cor(120, 230, 160),
    }
    txt = Foundation.NSAttributedString.alloc().initWithString_attributes_("SIM", attrs)
    t = txt.size()
    txt.drawAtPoint_(Foundation.NSMakePoint((1024 * s - t.width) / 2, (1024 * s - t.height) / 2))
    AppKit.NSGraphicsContext.restoreGraphicsState()
    return rep


def main() -> None:
    saida = Path(sys.argv[1])
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp) / "icone.iconset"
        d.mkdir()
        for base in (16, 32, 128, 256, 512):
            for escala in (1, 2):
                lado = base * escala
                nome = f"icon_{base}x{base}{'@2x' if escala == 2 else ''}.png"
                png = desenhar(lado).representationUsingType_properties_(AppKit.NSBitmapImageFileTypePNG, {})
                png.writeToFile_atomically_(str(d / nome), True)
        subprocess.run(["iconutil", "-c", "icns", str(d), "-o", str(saida)], check=True)


if __name__ == "__main__":
    main()
