"""Ficheiro .pcb_sim: ler, escrever e aplicar as entradas/saídas editadas à mão."""

import shutil
from pathlib import Path

import pytest

from pcbsim import kicad, projeto_sim
from pcbsim.cli import Editor, _build, carregar_projeto, main
from pcbsim.sim import InputModel, Simulacao

EX = Path(__file__).resolve().parent.parent / "examples"


@pytest.fixture
def reles(tmp_path) -> Path:
    d = tmp_path / "reles"
    shutil.copytree(EX / "reles-4-canais", d, ignore=shutil.ignore_patterns(".pcbsim", "*.pcb_sim"))
    return d


def _amb(alvo):
    cfg, sch, pcb, fw, usar = carregar_projeto(alvo)
    nl = kicad.load(sch, use_kicad_cli=False)
    amb, ver, _, usada = _build(nl, sch, usar, cfg, pcb)
    return cfg, amb, (nl, sch, pcb, usar, usada)


def _ext(amb):
    return {p.ref: p for p in amb.perifericos if p.local == "externo"}


def test_toml_ida_e_volta():
    doc = {
        "formato": "pcb_sim", "versao": 1, "nome": 'placa "x"',
        "placa": {"esquematico": "a.kicad_sch", "pcb": "a.kicad_pcb", "ligacoes": "cobre"},
        "externo": [{"id": "B1", "tipo": "botao", "conector": "J3.2", "parametros": {"premido": True}}],
        "peca": [{"id": "x", "tipo": "led", "reconhecer": {"valor": ["^X$"]}, "eletrico": {"vf_v": 2.0, "cores": {"r": 1.8}}, "unidades": [{"a": ["1"]}]}],
    }
    import tomllib

    assert tomllib.loads(projeto_sim.dumps(doc)) == doc


def _criado(pasta) -> Path:
    """O .pcb_sim que o `criar` escreveu no espaço de trabalho para esta pasta do KiCad."""
    from pcbsim import espaco

    return Path(espaco.Espaco.carregar().importados_de(pasta)[0]["placas"][0]["pcb_sim"])


def test_criar_e_validar(reles, capsys):
    from pcbsim import espaco

    antes = sorted(p.name for p in reles.iterdir())
    assert main(["criar", str(reles), "--sem-kicad-cli"]) == 0
    f = _criado(reles)
    assert f.parent.parent == espaco.raiz() and sorted(p.name for p in reles.iterdir()) == antes  # nada na pasta do KiCad
    texto = f.read_text(encoding="utf-8")
    assert 'reles-4-canais.kicad_sch"' in texto and 'ligacoes = "cobre"' in texto
    # O GPIO das cargas vem das pistas: não fica preso no ficheiro.
    assert "gpio =" not in texto
    with pytest.raises(SystemExit):
        main(["criar", str(reles), "--sem-kicad-cli"])
    assert main(["criar", str(reles), "--sem-kicad-cli", "--substituir"]) == 0 and _criado(reles) == f
    assert main(["criar", str(reles), "--sem-kicad-cli", "-o", str(reles.parent / "aqui.pcb_sim")]) == 0
    assert 'esquematico = "reles/reles-4-canais.kicad_sch"' in (reles.parent / "aqui.pcb_sim").read_text(encoding="utf-8")
    assert main(["validar", str(f), "--sem-kicad-cli"]) == 0
    assert "Carga" not in capsys.readouterr().err


def test_sem_externos_usa_os_da_placa(reles):
    _, amb, _ = _amb(reles)
    assert set(_ext(amb)) == {"J1", "J2", "J3", "J4", "USB1"}


def test_editar_retirar_e_acrescentar(reles):
    cfg, amb, (nl, sch, pcb, usar, usada) = _amb(reles)
    ed = Editor(cfg, nl, sch, pcb, usar, usada, amb)
    lista = ed.estado()["externos"]
    for e in lista:
        if e["id"] == "J4":
            e["ligado"] = False
        if e["id"] == "USB1":
            e["parametros"]["tensao_v"] = 12.0
    lista.insert(0, {"id": "BOTAO1", "tipo": "botao", "conector": "J1.1", "gpio": 4, "origem": "manual", "nome": "Teste", "_gpio_auto": False})
    amb2 = ed.aplicar(lista)
    f = reles / "reles.pcb_sim"
    assert f.exists()
    ext = _ext(amb2)
    assert "J4" not in ext and ext["USB1"].detalhes["tensao_v"] == 12.0
    b = ext["BOTAO1"]
    assert b.tipo == "botao" and b.gpio == 4 and b.ativo == "baixo"
    # J1.1 é um contacto do relé, não um GPIO: fica um aviso honesto.
    assert any("BOTAO1" in a.mensagem and "GPIO4" in a.mensagem for a in amb2.avisos)
    # A ordem do ficheiro é a ordem do painel.
    assert [p.ref for p in amb2.perifericos if p.local == "externo"][0] == "BOTAO1"
    # Abrir outra vez dá o mesmo.
    _, amb3, _ = _amb(f)
    assert list(_ext(amb3)) == list(ext)
    assert _ext(amb3)["USB1"].detalhes["tensao_v"] == 12.0
    # Guardar outra vez na janela não apaga o retirado (nem o faz voltar como novo).
    cfg3, amb3b, (nl3, sch3, pcb3, usar3, usada3) = _amb(f)
    ed3 = Editor(cfg3, nl3, sch3, pcb3, usar3, usada3, amb3b)
    lista3 = ed3.estado()["externos"]
    assert any(e["id"] == "J4" and e["ligado"] is False for e in lista3)
    amb4 = ed3.aplicar(lista3)
    assert "J4" not in _ext(amb4) and 'id = "J4"' in f.read_text(encoding="utf-8")
    # A fonte a 12 V em vez de 5 V muda o modelo elétrico (os 5 V passam a 12 V).
    assert amb3.rails.get("VCC") == 12.0 or 12.0 in amb3.rails.values()


def test_trocar_o_pino_de_uma_fonte_sem_ligacao(reles):
    cfg, amb, _ = _amb(reles)
    cfg.externos = projeto_sim.externos_atuais(amb)
    cfg.externos.append({"id": "BAT1", "tipo": "bateria", "conector": "J9.1", "parametros": {"tensao_v": 3.7}})
    projeto_sim.guardar(cfg)
    _, amb2, _ = _amb(cfg.caminho)
    assert "BAT1" not in _ext(amb2)
    assert any("J9.1" in a.mensagem for a in amb2.avisos)


def test_erros_de_ficheiro(tmp_path):
    f = tmp_path / "x.pcb_sim"
    f.write_text('formato = "pcb_sim"\n[[externo]]\ntipo = "botao"\n', encoding="utf-8")
    with pytest.raises(projeto_sim.ErroPcbSim, match="não tem id"):
        projeto_sim.carregar(f)
    f.write_text('[[externo]]\nid = "A"\ntipo = "foguete"\n', encoding="utf-8")
    with pytest.raises(projeto_sim.ErroPcbSim, match="desconhecido"):
        projeto_sim.carregar(f)
    f.write_text("isto não é toml = = \n", encoding="utf-8")
    with pytest.raises(projeto_sim.ErroPcbSim, match="TOML"):
        projeto_sim.carregar(f)


def test_fichas_de_pecas_no_ficheiro(reles):
    """Uma ficha escrita no .pcb_sim ganha às da biblioteca (é o que a IA acrescenta)."""
    cfg, amb, _ = _amb(reles)
    cfg.pecas = [{
        "id": "rele-especial", "tipo": "rele", "prioridade": 10,
        "reconhecer": {"valor": ["SRD-05VDC"]},
        "pinos": {"bobina_a": ["A1", "1"], "bobina_b": ["A2", "2"], "com": ["COM"], "no": ["NO"], "nc": ["NC"]},
        "eletrico": {"v_bobina_v": 24.0, "r_bobina_ohm": 1600.0, "operar": 0.75},
    }]
    projeto_sim.guardar(cfg)
    _, amb2, _ = _amb(cfg.caminho)
    assert amb2.pecas["K1"] == "rele-especial"
    k1 = next(p for p in amb2.perifericos if p.ref == "K1")
    assert k1.ativo == "nunca"  # bobina de 24 V com 5 V não fecha


def test_entrada_na_simulacao(reles):
    cfg, amb, _ = _amb(reles)
    cfg.externos = projeto_sim.externos_atuais(amb) + [{"id": "S1", "tipo": "interruptor", "conector": "J1.1", "gpio": 4}]
    projeto_sim.guardar(cfg)
    _, amb2, _ = _amb(cfg.caminho)
    sim = Simulacao(amb2, Path("/nao/existe.bin"), qemu="/bin/true")
    eventos = []
    sim.listeners.append(eventos.append)
    m = next(m for m in sim.models if m.p.ref == "S1")
    assert isinstance(m, InputModel) and not m.ativo and m.nivel() == 1  # ativo a 0, solto = 1
    assert sim.entrada("S1", True) and m.ativo and m.nivel() == 0
    assert eventos[-1].dados["texto"].startswith("ligado")
    sim.reconfigurar(amb)
    assert eventos[-1].tipo == "config" and not any(m.p.ref == "S1" for m in sim.models)


def test_criar_sem_firmware(reles, capsys):
    shutil.rmtree(reles / "firmware")
    assert main(["criar", str(reles), "--sem-kicad-cli"]) == 0
    texto = _criado(reles).read_text(encoding="utf-8")
    assert "não encontrei o firmware" in capsys.readouterr().out
    assert 'reles-4-canais.kicad_sch"' in texto


def test_criar_liga_so_a_fonte_principal():
    from pcbsim.board import Ambiente, Periferico

    def fonte(ref, v):
        return Periferico("fonte", ref, -1, "", f"/{v}V", {"nome": ref, "net": f"/{v}V", "tensao_v": v, "corrente_max_a": 1.0},
                          local="externo", conector=f"{ref}.1")

    amb = Ambiente(None, [fonte("J4", 3.3), fonte("J1", 12.0), fonte("J3", 5.0)], [])
    ligado = {e["id"]: e["ligado"] for e in projeto_sim.externos_para_criar(amb)}
    assert ligado == {"J4": False, "J1": True, "J3": False}


def test_guardar_mantem_comentarios_e_hexadecimal(tmp_path):
    """Guardar na janela reescreve o ficheiro: os comentários e o 0x3C não se podem perder."""
    d = tmp_path / "estacao"
    shutil.copytree(EX / "estacao", d, ignore=shutil.ignore_patterns(".pcbsim"))
    f = d / "estacao.pcb_sim"
    texto = f.read_text(encoding="utf-8").replace("tensao_v = 3.3\n", "tensao_v = 3.3  # fonte do laboratório\n", 1)
    texto = texto.replace('id = "J3.1"', '# potenciómetro do painel\nid = "J3.1"', 1)
    texto += (
        "\n# peça do Rafael: não apagar\n[[peca]]\nid = \"MEU-LED\"\ntipo = \"led\"\n"
        "reconhecer.valor = [\"LEDXYZ\"]\npinos = { anodo = [\"A\", \"2\"], catodo = [\"K\", \"1\"] }\n"
        "\n# nota no fim do ficheiro\n"
    )
    f.write_text(texto, encoding="utf-8")
    cfg = projeto_sim.carregar(f)
    j3 = next(e for e in cfg.externos if e["id"] == "J3.1")
    j3["parametros"]["tensao_v"] = 2.0
    projeto_sim.guardar(cfg)
    novo = f.read_text(encoding="utf-8")
    assert "tensao_v = 3.3  # fonte do laboratório" in novo
    assert "# potenciómetro do painel\nid = \"J3.1\"" in novo
    assert "# peça do Rafael: não apagar\n[[peca]]" in novo
    assert novo.rstrip().endswith("# nota no fim do ficheiro")
    assert "endereco = 0x3C" in novo and "endereco = 0x44" in novo
    assert 'pinos = { anodo = ["A", "2"], catodo = ["K", "1"] }' in novo and "[peca.pinos]" not in novo
    assert projeto_sim.carregar(f).externos == cfg.externos  # o conteúdo é o mesmo


def test_guardar_mantem_o_cabecalho_do_ficheiro(tmp_path):
    f = tmp_path / "x.pcb_sim"
    f.write_text("# A minha placa\n# segunda linha\n\nformato = \"pcb_sim\"\nversao = 1\n[placa]\nesquematico = \"x.kicad_sch\"\n", encoding="utf-8")
    projeto_sim.guardar(projeto_sim.carregar(f))
    novo = f.read_text(encoding="utf-8")
    assert novo.startswith("# A minha placa\n# segunda linha\n\nformato") and "Projeto de simulação do pcbsim" not in novo


def test_comentario_de_externo_retirado_nao_se_perde():
    antigo = 'formato = "pcb_sim"\n\n# o J9 é provisório\n[[externo]]\nid = "J9"\ntipo = "led"\n'
    novo = 'formato = "pcb_sim"\n'
    assert projeto_sim.com_comentarios(novo, antigo).rstrip().endswith("# o J9 é provisório")
