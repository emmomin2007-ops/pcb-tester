"""Índice local de componentes e datasheets (~/.pcbsim/componentes)."""

import http.server
import shutil
import threading
from pathlib import Path

import pytest

from pcbsim import componentes, kicad, servidor_mcp
from pcbsim.cli import _build, carregar_projeto, main
from pcbsim.netlist import Component, Netlist

EX = Path(__file__).resolve().parent.parent / "examples"


def _pdf(paginas: list[str]) -> bytes:
    """Um PDF mínimo com texto (Helvetica, só ASCII), uma página por entrada."""
    n = len(paginas)
    objs = ["<< /Type /Catalog /Pages 2 0 R >>",
            f"<< /Type /Pages /Kids [{' '.join(f'{4 + 2 * i} 0 R' for i in range(n))}] /Count {n} >>",
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    for i, texto in enumerate(paginas):
        linhas = " ".join("(" + l.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") + ") Tj T*" for l in texto.split("\n"))
        stream = f"BT /F1 12 Tf 14 TL 72 720 Td {linhas} ET"
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> /Contents {5 + 2 * i} 0 R >>")
        objs.append(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")
    out, offs = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offs)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out


PAGINAS = [
    "AMS1117 1A LOW DROPOUT VOLTAGE REGULATOR\nAdvanced Monolithic Systems",
    "ELECTRICAL CHARACTERISTICS\nDropout Voltage 1.1 V typical at 800 mA",
    "Thermal Resistance 15 C/W\nMaximum junction temperature 125 C",
]


@pytest.fixture
def servidor():
    """Servidor HTTP local: caminho -> (código, tipo, bytes). Devolve (base, rotas, pedidos)."""
    rotas: dict[str, tuple[int, str, bytes]] = {}
    pedidos: list[str] = []

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            pedidos.append(self.path)
            cod, tipo, corpo = rotas.get(self.path, (404, "text/plain", b"nao"))
            self.send_response(cod)
            self.send_header("Content-Type", tipo)
            self.send_header("Content-Length", str(len(corpo)))
            self.end_headers()
            self.wfile.write(corpo)

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}", rotas, pedidos
    srv.shutdown()


@pytest.fixture
def reles(tmp_path) -> Path:
    d = tmp_path / "reles"
    shutil.copytree(EX / "reles-4-canais", d, ignore=shutil.ignore_patterns(".pcbsim", "*.pcb_sim"))
    return d


def _comp(ref="U1", valor="", **campos) -> Component:
    return Component(ref=ref, value=valor, lib_id="x:y", footprint="Package_TO_SOT_SMD:SOT-223-3_TabPin2", fields=campos)


def _nl(*comps) -> Netlist:
    nl = Netlist()
    for c in comps:
        nl.components[c.ref] = c
    return nl


def test_mpn_e_dados_do_esquematico(tmp_path):
    assert componentes.mpn_norm(" lm358dr-tr ") == "LM358DR"
    assert componentes.mpn_norm("LT1763CS8#PBF") == "LT1763CS8"
    assert componentes.mpn_norm("AMS1117 3.3") == "AMS11173.3"
    # MPN em campos com nomes diferentes; fabricante e LCSC.
    d = componentes.dados_de(_comp(valor="LDO", **{"Manufacturer Part Number": "AMS1117-3.3", "MANUFACTURER": "AMS", "LCSC Part #": "C6186"}))
    assert (d.mpn, d.fabricante, d.lcsc, d.url) == ("AMS1117-3.3", "AMS", "C6186", "")
    # Sem MPN: o valor, se for de uma peça concreta com datasheet ou fabricante.
    d = componentes.dados_de(_comp(valor="BC547A", Datasheet="https://x/bc547.pdf"))
    assert (d.mpn, d.url) == ("BC547A", "https://x/bc547.pdf")
    assert componentes.dados_de(_comp(valor="SRD-05VDC-SL-C", MANUFACTURER="SONGLE")).fabricante == "SONGLE"
    # Valores genéricos, "~" e peças sem nada ficam de fora.
    assert componentes.dados_de(_comp(valor="10k", Datasheet="https://x/r.pdf")) is None
    assert componentes.dados_de(_comp(valor="BC547A", Datasheet="~")) is None
    assert componentes.dados_de(_comp(valor="MountingHole")) is None
    # Datasheet num PDF do projeto (${KIPRJMOD} ou caminho relativo).
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "u1.pdf").write_bytes(_pdf(["x"]))
    d = componentes.dados_de(_comp(valor="XYZ1", Datasheet="${KIPRJMOD}/docs/u1.pdf"), tmp_path)
    assert d.url == str((tmp_path / "docs" / "u1.pdf").resolve())
    assert componentes.dados_de(_comp(valor="XYZ1", Datasheet="docs/u1.pdf"), tmp_path).url == d.url
    assert componentes.dados_de(_comp(valor="XYZ1", Datasheet="www.ti.com/lit/ds/x.pdf")).url == "https://www.ti.com/lit/ds/x.pdf"


def test_registar_projeto(reles):
    cfg, sch, pcb, fw, usar = carregar_projeto(reles)
    nl = kicad.load(sch, use_kicad_cli=False)
    amb, _, _, _ = _build(nl, sch, usar, cfg, pcb)
    with componentes.Indice() as ind:
        assert ind.pasta == componentes.raiz() and ind.pasta.is_dir()
        mpns = ind.registar(nl, sch.resolve(), amb.pecas, sch.parent)
        assert set(mpns) == {"1N4007", "AMS1117-3.3", "BC547A", "CH340C", "ESP32-WROOM-32", "MBT3904DW1", "PC817", "SRD-05VDC-SL-C"}
        bc = ind.componente("bc547a")
        assert bc["ficha"] == "BC547" and bc["url"].endswith("BC546-550-DTE.pdf") and bc["datasheet"] is None
        assert bc["projetos"] == [{"projeto": str(sch.resolve()), "referencias": ["Q2", "Q3", "Q4", "Q5"]}]
        assert ind.componente("SRD-05VDC-SL-C")["fabricante"] == "SONGLE RELAY"
        assert len(ind.listar(projeto=sch.resolve())) == 8 and ind.listar(projeto="/outro") == []
        # Pesquisa sem datasheets: MPN, fabricante (por prefixo também).
        assert [c["mpn"] for c in ind.procurar("songle")] == ["SRD-05VDC-SL-C"]
        assert [c["mpn"] for c in ind.procurar("AMS1117")] == ["AMS1117-3.3"]
        assert [c["mpn"] for c in ind.procurar("MBT39")] == ["MBT3904DW1"]
        # Voltar a registar: o uso acompanha a placa (peças tiradas deixam de aparecer).
        del nl.components["Q2"]
        ind.registar(nl, sch.resolve(), amb.pecas, sch.parent)
        assert ind.componente("BC547A")["projetos"][0]["referencias"] == ["Q3", "Q4", "Q5"]


def test_descarregar_ler_e_procurar(servidor):
    base, rotas, pedidos = servidor
    rotas["/ds/ams1117.pdf"] = (200, "application/pdf", _pdf(PAGINAS))
    nl = _nl(_comp("U1", "AMS1117-3.3", Datasheet=f"{base}/ds/ams1117.pdf", Manufacturer="Advanced Monolithic"),
             _comp("U2", "AMS1117-3.3", Datasheet=f"{base}/ds/ams1117.pdf"))
    with componentes.Indice() as ind:
        ind.registar(nl, "/placa.kicad_sch")
        c = ind.obter("AMS1117-3.3")
        ds = c["datasheet"]
        assert ds["paginas"] == 3 and ds["erro"] == "" and ds["url"] == f"{base}/ds/ams1117.pdf"
        f = Path(ds["ficheiro"])
        assert f.is_file() and f.parent == ind.pasta / "datasheets" / "Advanced_Monolithic"
        assert f.name.startswith("AMS1117-3.3-") and f.read_bytes().startswith(b"%PDF")
        assert c["projetos"][0]["referencias"] == ["U1", "U2"]
        # Já está no índice: não descarrega outra vez (nem com o mesmo url).
        ind.obter("ams1117-3.3")
        ind.obter("AMS1117-3.3", url=f"{base}/ds/ams1117.pdf")
        assert pedidos == ["/ds/ams1117.pdf"]
        ind.obter("AMS1117-3.3", forcar=True)
        assert len(pedidos) == 2 and ind.componente("AMS1117-3.3")["datasheet"]["paginas"] == 3
        c, pags = ind.ler("AMS1117-3.3", "2")
        assert pags[0][0] == 2 and "Dropout Voltage 1.1 V" in pags[0][1]
        assert [n for n, _ in ind.ler("AMS1117-3.3", "")[1]] == [1, 2, 3]
        # Procurar no texto das páginas diz a página.
        res = ind.procurar("dropout 800")
        assert [r["mpn"] for r in res] == ["AMS1117-3.3"]
        assert [p["n"] for p in res[0]["paginas_encontradas"]] == [2]
        assert "[Dropout]" in res[0]["paginas_encontradas"][0]["trecho"] or "[dropout]" in res[0]["paginas_encontradas"][0]["trecho"].lower()
        assert [p["n"] for p in ind.procurar("junction", mpn="AMS1117-3.3")[0]["paginas_encontradas"]] == [3]
        assert ind.procurar("junction", mpn="OUTRO") == []
    # Abrir outra vez (outra sessão) dá o mesmo.
    with componentes.Indice() as ind:
        assert ind.componente("AMS1117-3.3")["datasheet"]["paginas"] == 3
        assert ind.procurar("thermal resistance")[0]["mpn"] == "AMS1117-3.3"


def test_falhas_de_descarga(servidor, tmp_path):
    base, rotas, _ = servidor
    rotas["/pagina.html"] = (200, "text/html", b"<!DOCTYPE html><html><body>Datasheet viewer</body></html>")
    nl = _nl(_comp("U1", "CH340C", Datasheet=f"{base}/pagina.html"), _comp("U2", "PC817", Datasheet=f"{base}/falta.pdf"),
             _comp("K1", "SRD-05VDC-SL-C", Manufacturer="SONGLE"))
    with componentes.Indice() as ind:
        ind.registar(nl, "/placa.kicad_sch")
        with pytest.raises(componentes.ErroComponentes, match="não deu um PDF \\(uma página HTML\\)"):
            ind.obter("CH340C")
        assert ind.componente("CH340C")["falha"]["erro"].startswith(f"{base}/pagina.html não deu um PDF")
        with pytest.raises(componentes.ErroComponentes, match="respondeu 404"):
            ind.obter("PC817")
        with pytest.raises(componentes.ErroComponentes, match="não tem o campo Datasheet"):
            ind.obter("SRD-05VDC-SL-C")
        with pytest.raises(componentes.ErroComponentes, match="não está no índice"):
            ind.obter("NAO-EXISTE")
        with pytest.raises(componentes.ErroComponentes, match="ainda não foi descarregada"):
            ind.ler("PC817")
        # Um PDF descarregado à mão resolve, e a falha desaparece.
        pdf = tmp_path / "ch340.pdf"
        pdf.write_bytes(_pdf(["CH340C USB to serial", "Supply 5 V or 3.3 V"]))
        c = ind.obter("CH340C", ficheiro=pdf)
        assert c["datasheet"]["paginas"] == 2 and c["falha"] is None and c["datasheet"]["url"] == ""
        # Com outro url, substitui o PDF antigo.
        rotas["/ch340-v2.pdf"] = (200, "application/pdf", _pdf(["CH340C rev 2"]))
        antigo = Path(c["datasheet"]["ficheiro"])
        c = ind.obter("CH340C", url=f"{base}/ch340-v2.pdf")
        assert c["datasheet"]["paginas"] == 1 and not antigo.exists() and Path(c["datasheet"]["ficheiro"]).exists()
        assert ind.procurar("serial") == [] and ind.procurar("rev")[0]["mpn"] == "CH340C"


def test_pdf_cifrado_sem_palavra_passe():
    pypdf = pytest.importorskip("pypdf")
    pytest.importorskip("cryptography")
    import io

    w = pypdf.PdfWriter(clone_from=pypdf.PdfReader(io.BytesIO(_pdf(["Encrypted datasheet page"]))))
    w.encrypt(user_password="", owner_password="dono", algorithm="AES-128")
    buf = io.BytesIO()
    w.write(buf)
    paginas, erro = componentes.texto_pdf(buf.getvalue())
    assert erro == "" and "Encrypted datasheet page" in paginas[0]
    assert componentes.texto_pdf(b"%PDF-1.4 partido")[1].startswith("não consegui ler o PDF")


def test_pdf_grande_fica_com_as_primeiras_paginas(monkeypatch):
    monkeypatch.setattr(componentes, "MAX_PAGINAS_TEXTO", 2)
    paginas, erro = componentes.texto_pdf(_pdf(["um", "dois", "tres"]))
    assert len(paginas) == 2 and erro == "só as primeiras 2 páginas (de 3) têm texto no índice"


def test_intervalo_de_paginas():
    assert componentes.intervalo("1-3,7", 10) == [1, 2, 3, 7]
    assert componentes.intervalo("8-", 10) == [8, 9, 10]
    assert componentes.intervalo("2,2,3", 3) == [2, 3]
    assert componentes.intervalo("1-100", 50) == list(range(1, componentes.MAX_PAGINAS + 1))
    with pytest.raises(componentes.ErroComponentes):
        componentes.intervalo("um", 10)
    with pytest.raises(componentes.ErroComponentes, match="tem 3 página"):
        componentes.intervalo("5-9", 3)


def test_sem_fts5(servidor, monkeypatch):
    """Sem FTS5 no SQLite (há Pythons sem ele), a pesquisa faz-se com LIKE."""
    base, rotas, _ = servidor
    rotas["/a.pdf"] = (200, "application/pdf", _pdf(PAGINAS))
    with monkeypatch.context() as m:  # só isto (o PCBSIM_CASA do conftest fica)
        m.setattr(componentes, "_fts5_disponivel", lambda: False)
        with componentes.Indice() as ind:
            assert not ind.fts
            ind.registar(_nl(_comp("U1", "AMS1117-3.3", Datasheet=f"{base}/a.pdf")), "/p.kicad_sch")
            ind.obter("AMS1117-3.3")
            res = ind.procurar("dropout 800")
            assert res[0]["mpn"] == "AMS1117-3.3" and res[0]["paginas_encontradas"][0]["n"] == 2
            assert "[Dropout]" in res[0]["paginas_encontradas"][0]["trecho"]
            assert ind.procurar("ams1117")[0]["mpn"] == "AMS1117-3.3"
    # Com FTS5 outra vez, a pesquisa refaz-se a partir das tabelas.
    with componentes.Indice() as ind:
        assert ind.fts
        assert ind.procurar("dropout 800")[0]["paginas_encontradas"][0]["n"] == 2


def test_mcp_procurar_e_ler(reles, servidor):
    base, rotas, _ = servidor
    rotas["/bc547.pdf"] = (200, "application/pdf", _pdf(["BC547 NPN general purpose", "hFE min 110 at 2 mA"]))
    nomes = {t["name"] for t in servidor_mcp.tratar({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]}
    assert {"procurar_componente", "ler_datasheet"} <= nomes

    def chamar(nome, **args):
        r = servidor_mcp.tratar({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": nome, "arguments": args}})
        return r["result"]["isError"], r["result"]["content"][0]["text"]

    erro, t = chamar("procurar_componente", projeto=str(reles))
    assert not erro and "8 componente(s)" in t and "BC547A" in t and "em reles-4-canais: Q2, Q3, Q4, Q5" in t
    # O esquemático tem o url da TME (sem rede nos testes): a IA dá outro.
    erro, t = chamar("ler_datasheet", mpn="BC547A", url=f"{base}/bc547.pdf", paginas="2")
    assert not erro and "--- página 2 ---" in t and "hFE min 110" in t and "datasheet com 2 página(s)" in t
    erro, t = chamar("procurar_componente", texto="hFE", mpn="BC547A")
    assert not erro and "p. 2:" in t
    erro, t = chamar("ler_datasheet", mpn="NAO-EXISTE")
    assert erro and "não está no índice" in t
    erro, t = chamar("procurar_componente")
    assert erro
    # O inspecionar_placa põe a placa no índice.
    with componentes.Indice() as ind:
        ind.con.execute("DELETE FROM uso")
        ind.con.commit()
    erro, t = chamar("inspecionar_placa", projeto=str(reles))
    assert not erro
    with componentes.Indice() as ind:
        assert ind.componente("PC817")["projetos"]


def test_cli_componentes(reles, servidor, capsys):
    assert main(["componentes", str(reles), "--sem-kicad-cli"]) == 0
    out = capsys.readouterr().out
    assert "8 componente(s) de reles-4-canais.kicad_sch no índice" in out and "datasheet por descarregar" in out
    assert "--descarregar" in out
    base, rotas, _ = servidor
    rotas["/pc817.pdf"] = (200, "application/pdf", _pdf(["PC817 photocoupler", "CTR 50 to 600 percent"]))
    with componentes.Indice() as ind:
        ind.obter("PC817", url=f"{base}/pc817.pdf")
    assert main(["componentes", "--procurar", "CTR"]) == 0
    out = capsys.readouterr().out
    assert "PC817" in out and "p. 2:" in out
    assert main(["componentes", "--procurar", "nada-disto"]) == 0
    assert "Nada encontrado." in capsys.readouterr().out
    # criar e simular põem as peças no índice sozinhos.
    assert main(["criar", str(reles), "--sem-kicad-cli"]) == 0
    with componentes.Indice() as ind:
        assert ind.componente("CH340C") is not None
