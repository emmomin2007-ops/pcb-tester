"""Modelos 3D do KiCad: onde se encontram e como a janela os pede."""

import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from pcbsim import kicad_pcb, modelos3d

EX = Path(__file__).resolve().parent.parent / "examples"
RELES = EX / "reles-4-canais"


@pytest.fixture(autouse=True)
def sem_sistema(tmp_path, monkeypatch):
    """Sem instalação do KiCad nem rede: só o projeto e uma cache temporária."""
    monkeypatch.setattr(modelos3d, "SISTEMA", [])
    monkeypatch.setattr(modelos3d, "CACHE", tmp_path / "cache")
    for v in ("KICAD9_3DMODEL_DIR", "KICAD8_3DMODEL_DIR", "KICAD7_3DMODEL_DIR", "KICAD6_3DMODEL_DIR", "KISYS3DMOD"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setattr(modelos3d, "_descarregar", lambda rel: None)


def test_modelo_do_projeto():
    local, oficial = modelos3d.resolve("${KIPRJMOD}/lib/3dmodel/SRD-05VDC-SL-C.step", RELES)
    assert local == RELES / "lib/3dmodel/SRD-05VDC-SL-C.step" and oficial is None
    data, fmt = modelos3d.obter("${KIPRJMOD}/lib/3dmodel/SW_SPST_TL3342.wrl", RELES)
    assert fmt == "wrl" and data


def test_extensao_alternativa_e_cache(tmp_path):
    rel = "Resistor_SMD.3dshapes/R_0805_2012Metric"
    destino = modelos3d.CACHE / (rel + ".step")
    destino.parent.mkdir(parents=True)
    destino.write_bytes(b"ISO-10303-21;\n")
    local, oficial = modelos3d.resolve("${KICAD6_3DMODEL_DIR}/" + rel + ".wrl", tmp_path)
    assert local == destino and oficial == rel + ".wrl"
    assert modelos3d.obter("${KICAD6_3DMODEL_DIR}/" + rel + ".wrl", tmp_path)[1] == "step"


def test_variavel_de_ambiente_ganha(tmp_path, monkeypatch):
    d = tmp_path / "kicad3d" / "LED_SMD.3dshapes"
    d.mkdir(parents=True)
    (d / "LED_0805_2012Metric.wrl").write_text("#VRML V2.0 utf8\n")
    monkeypatch.setenv("KICAD8_3DMODEL_DIR", str(tmp_path / "kicad3d"))
    local, _ = modelos3d.resolve("${KICAD8_3DMODEL_DIR}/LED_SMD.3dshapes/LED_0805_2012Metric.wrl", tmp_path)
    assert local == d / "LED_0805_2012Metric.wrl"


def test_so_ficheiros_de_modelo(tmp_path):
    (tmp_path / "segredo.txt").write_text("x")
    assert modelos3d.resolve("${KIPRJMOD}/segredo.txt", tmp_path) == (None, None)
    assert modelos3d.obter("/etc/passwd", tmp_path) is None


def test_sem_modelo_nem_rede(tmp_path):
    assert modelos3d.obter("${KICAD6_3DMODEL_DIR}/Nada.3dshapes/X.wrl", tmp_path) is None


def test_placa_lista_os_modelos():
    placa = kicad_pcb.parse_pcb(RELES / "reles-4-canais.kicad_pcb")
    unicos = placa["modelos3d"]
    assert len(unicos) == len(set(unicos)) == 16
    k1 = next(c for c in placa["componentes"] if c["ref"] == "K1")
    assert unicos[k1["modelos"][0]["id"]].endswith("SRD-05VDC-SL-C.step")


def test_servidor_so_serve_modelos_da_placa():
    from pcbsim.board import Ambiente
    from pcbsim.server import serve
    from pcbsim.sim import Simulacao

    placa = kicad_pcb.parse_pcb(RELES / "reles-4-canais.kicad_pcb")
    sim = Simulacao(Ambiente(None, [], []), Path("/nao/existe.bin"), qemu="/bin/true", placa=placa, nome="t")
    httpd = serve(sim, port=0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        i = next(n for n, f in enumerate(placa["modelos3d"]) if f.endswith("SRD-05VDC-SL-C.step"))
        with urllib.request.urlopen(f"{base}/modelo/{i}") as r:
            assert r.headers["X-Formato"] == "step" and r.read().startswith(b"ISO-10303")
        for mau in ("999", "abc", "..%2F..%2Fetc%2Fpasswd"):
            with pytest.raises(urllib.error.HTTPError) as e:
                urllib.request.urlopen(f"{base}/modelo/{mau}")
            assert e.value.code == 404
    finally:
        httpd.shutdown()
