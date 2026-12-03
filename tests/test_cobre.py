"""Ligações a partir do cobre da PCB: a placa tal como vai ser fabricada."""

from pathlib import Path

import pytest

from pcbsim import cobre, kicad
from pcbsim.cobre import Cap, Poly, _rect, _roundrect, _touch

EX = Path(__file__).resolve().parent.parent / "examples"
RELES = EX / "reles-4-canais" / "reles-4-canais"


def _copia(tmp_path: Path, editar) -> tuple[Path, Path]:
    """Copia a placa de relés para tmp_path, alterando o texto do .kicad_pcb."""
    sch = tmp_path / "reles-4-canais.kicad_sch"
    pcb = tmp_path / "reles-4-canais.kicad_pcb"
    sch.write_text(RELES.with_suffix(".kicad_sch").read_text(encoding="utf-8"), encoding="utf-8")
    pcb.write_text(editar(RELES.with_suffix(".kicad_pcb").read_text(encoding="utf-8")), encoding="utf-8")
    return sch, pcb


def _pista(texto: str, a, b, net: int = 0) -> str:
    seg = f'  (segment (start {a[0]} {a[1]}) (end {b[0]} {b[1]}) (width 0.2) (layer "F.Cu") (net {net}) (tstamp 00000000-0000-0000-0000-0000000000aa))\n'
    return texto.rstrip()[:-1] + seg + ")\n"


def _pad_xy(ref: str, num: str):
    c = cobre.load_copper(RELES.with_suffix(".kicad_pcb"))
    it = next(i for i in c.itens if i.tipo == "pad" and i.ref == ref and i.pad == num)
    return it.x, it.y


def test_geometria_basica():
    assert _touch(Cap(0, 0, 10, 0, 0.5), Cap(5, 0.9, 5, 5, 0.5))
    assert not _touch(Cap(0, 0, 10, 0, 0.5), Cap(5, 1.1, 5, 5, 0.5))
    quad = _rect(0, 0, 2, 2, 0)
    assert _touch(quad, Cap(1.2, 0, 3, 0, 0.25))  # a pista entra no pad
    assert not _touch(quad, Cap(1.3, 0, 3, 0, 0.25))
    assert _touch(quad, Cap(0, 0, 0, 0, 0.1))  # via dentro do pad
    # pad redondo-retangular: o canto arredondado não toca no que fica mesmo na esquina
    rr = _roundrect(0, 0, 2, 2, 0, 0.5)
    assert not _touch(rr, Cap(1.05, 1.05, 1.05, 1.05, 0.02))
    assert _touch(_rect(0, 0, 2, 2, 0), Cap(1.0, 1.0, 1.0, 1.0, 0.02))
    # polígono grande (zona) com índice de arestas
    zona = Poly([(x, 0) for x in range(0, 50)] + [(49, 30), (0, 30)])
    assert zona.contains(10.5, 10.5)
    assert _touch(zona, _rect(20, 15, 1, 1, 30))
    assert not _touch(zona, _rect(20, 32, 1, 1, 0))


@pytest.mark.parametrize("proj", ["reles-4-canais/reles-4-canais", "blink/blink"])
def test_exemplos_sem_erros_de_cobre(proj):
    base = EX / proj
    nl = kicad.load(base.with_suffix(".kicad_sch"), use_kicad_cli=False)
    amb, ver = cobre.environment(nl, base.with_suffix(".kicad_pcb"))
    assert [e.mensagem for e in ver.erros if e.gravidade == "erro"] == []
    assert amb.origem == "cobre da PCB"
    assert amb.alimentacao == ""
    assert not any(p.detalhes.get("avaria") for p in amb.perifericos)


def test_reles_cobre_igual_ao_ficheiro():
    """As ilhas de cobre batem com as nets que o KiCad escreveu em cada pad."""
    c = cobre.load_copper(RELES.with_suffix(".kicad_pcb"))
    ilhas_por_net: dict[str, set[int]] = {}
    nets_por_ilha: dict[int, set[str]] = {}
    for i, it in enumerate(c.itens):
        if it.tipo == "pad" and it.net_ficheiro and not it.net_ficheiro.startswith("unconnected-"):
            ilhas_por_net.setdefault(it.net_ficheiro, set()).add(c.ilha[i])
            nets_por_ilha.setdefault(c.ilha[i], set()).add(it.net_ficheiro)
    assert all(len(v) == 1 for v in ilhas_por_net.values())
    assert all(len(v) == 1 for v in nets_por_ilha.values())


def test_reles_botoes_desalinhados_com_o_esquematico():
    """Na placa original, SW1/SW2 estão ligados na PCB mas sem ligação no esquemático."""
    nl = kicad.load(RELES.with_suffix(".kicad_sch"), use_kicad_cli=False)
    ver = cobre.verify(nl, cobre.load_copper(RELES.with_suffix(".kicad_pcb")))
    soltos = [e for e in ver.erros if e.tipo == "solto"]
    assert sorted(r for e in soltos for r in e.refs) == ["SW1", "SW2"]
    assert all(e.gravidade == "aviso" and e.pontos for e in soltos)


def test_pista_cortada_desliga_o_rele(tmp_path):
    # Tira um troço da pista do GPIO21 (net 16, "/IO_21") no lado de baixo.
    corte = "(segment locked (start 111.741671 94.991817) (end 124.949671 94.991817)"
    sch, pcb = _copia(tmp_path, lambda t: "\n".join(l for l in t.splitlines() if corte not in l) + "\n")
    amb, ver = cobre.environment(kicad.load(sch, use_kicad_cli=False), pcb)
    abertos = [e for e in ver.erros if e.tipo == "aberto"]
    assert len(abertos) == 1 and abertos[0].nets == ["/IO_21"] and abertos[0].gravidade == "erro"
    assert abertos[0].linhas  # ligação em falta para desenhar na placa
    avariados = {p.ref: p for p in amb.perifericos if p.detalhes.get("avaria")}
    assert set(avariados) == {"D2", "K1", "J1"}
    assert all(p.gpio == -2 and p.detalhes["gpio_esquema"] == 21 for p in avariados.values())
    # Os outros canais continuam a funcionar.
    k2 = next(p for p in amb.perifericos if p.ref == "K2")
    assert k2.gpio == 19 and not k2.detalhes.get("avaria")
    assert amb.alimentacao == ""


def test_curto_na_alimentacao_nao_arranca(tmp_path):
    a, b = _pad_xy("U4", "1"), _pad_xy("U4", "2")  # GND e +3.3V do módulo
    sch, pcb = _copia(tmp_path, lambda t: _pista(t, a, b))
    amb, ver = cobre.environment(kicad.load(sch, use_kicad_cli=False), pcb)
    assert "não arranca" in amb.alimentacao
    curtos = [e for e in ver.erros if e.tipo == "curto"]
    assert len(curtos) == 1 and set(curtos[0].nets) == {"GND", "+3.3V"} and curtos[0].pontos
    assert sum(1 for x in amb.avisos if x.mensagem == amb.alimentacao) == 1


def test_curto_entre_gpios(tmp_path):
    nl = kicad.load(RELES.with_suffix(".kicad_sch"), use_kicad_cli=False)
    io19 = nl.components["U4"].pin_by_name("IO19").number
    a, b = _pad_xy("U4", "33"), _pad_xy("U4", io19)
    sch, pcb = _copia(tmp_path, lambda t: _pista(t, a, b))
    amb, ver = cobre.environment(kicad.load(sch, use_kicad_cli=False), pcb)
    assert any(e.tipo == "curto" and set(e.nets) == {"/IO_19", "/IO_21"} for e in ver.erros)
    assert any("GPIO21 está em curto com o GPIO19" in x.mensagem for x in amb.avisos)
    assert amb.alimentacao == ""


def test_pad_sem_componente_no_esquematico_e_peca_em_falta(tmp_path):
    # Apaga o LED D2 da PCB: o esquemático tem-no, a placa não.
    def tirar_d2(t: str) -> str:
        i = t.index('(property "Reference" "D2"') if '(property "Reference" "D2"' in t else t.index('(fp_text reference "D2"')
        start = t.rindex("(footprint ", 0, i)
        depth, j = 0, start
        while True:
            if t[j] == "(":
                depth += 1
            elif t[j] == ")":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        return t[:start] + t[j + 1 :]

    sch, pcb = _copia(tmp_path, tirar_d2)
    amb, ver = cobre.environment(kicad.load(sch, use_kicad_cli=False), pcb)
    assert any(e.tipo == "falta" and e.refs == ["D2"] for e in ver.erros)
    d2 = next(p for p in amb.perifericos if p.ref == "D2")
    assert d2.detalhes.get("avaria")
