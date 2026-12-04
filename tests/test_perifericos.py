"""Catálogo de periféricos: fichas [[periferico]] e `predefinicao` nos [[externo]]."""

import json
import shutil
import tomllib
from pathlib import Path

import pytest

from pcbsim import kicad, perifericos, projeto_sim, servidor_mcp
from pcbsim.cli import Editor, _build, carregar_projeto, main

EX = Path(__file__).resolve().parent.parent / "examples"


@pytest.fixture(autouse=True)
def casa(tmp_path, monkeypatch) -> Path:
    """Um ~/.pcbsim vazio, para as fichas do utilizador de quem corre os testes não contarem."""
    d = tmp_path / "casa"
    monkeypatch.setenv("PCBSIM_CASA", str(d))
    return d


@pytest.fixture
def estacao(tmp_path) -> Path:
    d = tmp_path / "estacao"
    shutil.copytree(EX / "estacao", d, ignore=shutil.ignore_patterns(".pcbsim"))
    return d


def _ficha(pasta: Path, nome: str, texto: str) -> Path:
    pasta.mkdir(parents=True, exist_ok=True)
    f = pasta / nome
    f.write_text(texto, encoding="utf-8")
    return f


def _amb(alvo):
    cfg, sch, pcb, fw, usar = carregar_projeto(alvo)
    nl = kicad.load(sch, use_kicad_cli=False)
    amb, ver, _, usada = _build(nl, sch, usar, cfg, pcb)
    return cfg, amb, (nl, sch, pcb, usar, usada)


def _ext(amb):
    return {p.ref: p for p in amb.perifericos if p.local == "externo"}


def _mudar_externo(f: Path, eid: str, **campos) -> None:
    """Muda um [[externo]] de um .pcb_sim (campos a None saem)."""
    cfg = projeto_sim.carregar(f)
    for e in cfg.externos:
        if e["id"] == eid:
            for k, v in campos.items():
                if v is None:
                    e.pop(k, None)
                else:
                    e[k] = v
    projeto_sim.guardar(cfg)


def test_catalogo_do_pcbsim_e_valido():
    cat = perifericos.catalogo()
    assert cat.erros == []
    assert len(cat.fichas) >= 15
    for f in cat.lista():
        assert f.motor in projeto_sim.TIPOS and f.categoria in perifericos.CATEGORIAS and f.nome and f.origem == "pcbsim"
        assert set(f.parametros) <= perifericos.PARAMETROS[f.motor]
    assert cat.get("fonte-bancada-24v").parametros == {"tensao_v": 24.0, "corrente_max_a": 3.0}
    assert cat.get("usb-2-0").parametros["corrente_max_a"] == 0.5
    assert cat.get("oled-ssd1306-0x3d").parametros == {"endereco": 0x3D}
    assert cat.get("sht31-0x45").parametros["endereco"] == 0x45
    # Por categoria, pela ordem dos ficheiros.
    cats = [f.categoria for f in cat.lista()]
    assert cats == sorted(cats, key=list(perifericos.CATEGORIAS).index)
    assert [f.id for f in cat.lista()][:3] == ["fonte-bancada-5v", "fonte-bancada-12v", "fonte-bancada-24v"]
    j = cat.para_json()
    assert j[0]["categoria_nome"] == "Alimentação" and j[0]["tipo"] == projeto_sim.TIPOS["fonte"]


def test_projeto_ganha_ao_utilizador_e_este_ao_pcbsim(tmp_path, casa):
    _ficha(perifericos.dir_utilizador(), "minhas.toml", """
[[periferico]]
id = "fonte-bancada-5v"
motor = "fonte"
nome = "A minha fonte de 5 V"
categoria = "alimentacao"
parametros = { tensao_v = 5.2 }

[[periferico]]
id = "bateria-lv"
motor = "bateria"
nome = "Bateria LV"
categoria = "alimentacao"
parametros = { tensao_v = 25.9, capacidade_mah = 5000 }
""")
    proj = tmp_path / "proj"
    _ficha(proj / perifericos.PASTA_PROJETO, "placa.toml", """
[[periferico]]
id = "fonte-bancada-5v"
motor = "fonte"
nome = "Fonte do laboratório"
categoria = "alimentacao"
parametros = { tensao_v = 5.3 }
""")
    assert perifericos.dir_utilizador() == casa / "biblioteca" / "perifericos"
    so_utilizador = perifericos.catalogo()
    assert so_utilizador.get("fonte-bancada-5v").parametros == {"tensao_v": 5.2}
    assert so_utilizador.get("fonte-bancada-5v").origem == "utilizador"
    assert so_utilizador.get("bateria-lv").parametros["capacidade_mah"] == 5000.0
    com_projeto = perifericos.catalogo(proj)
    f = com_projeto.get("fonte-bancada-5v")
    assert (f.nome, f.parametros, f.origem) == ("Fonte do laboratório", {"tensao_v": 5.3}, "projeto")
    assert com_projeto.get("bateria-lv").origem == "utilizador"
    assert com_projeto.get("fonte-bancada-24v").origem == "pcbsim"
    assert com_projeto.erros == []


def test_fichas_com_erros(casa):
    pasta = perifericos.dir_utilizador()
    _ficha(pasta, "partido.toml", "[[periferico]\nid = ")
    _ficha(pasta, "erros.toml", """
[[periferico]]
id = "Maiusculas"
motor = "fonte"
nome = "x"

[[periferico]]
id = "motor-x"
motor = "motor"
nome = "x"

[[periferico]]
id = "cat-x"
motor = "fonte"
nome = "x"
categoria = "nada"

[[periferico]]
id = "par-x"
motor = "fonte"
nome = "x"
parametros = { cor = "verde" }

[[periferico]]
id = "cor-x"
motor = "led"
nome = "x"
parametros = { cor = "roxo" }

[[periferico]]
id = "nivel-x"
motor = "entrada"
nome = "x"
parametros = { nivel = 2 }

[[periferico]]
id = "can-x"
motor = "can"
nome = "x"
categoria = "can"
parametros = { periodicos = ["100#1@50"] }

[[periferico]]
id = "sem-nome"
motor = "led"

[[periferico]]
id = "boa"
motor = "can"
nome = "Nó CAN de teste"
categoria = "can"
parametros = { periodicos = ["100#01@50", "x1ABCDEF0#0102@100"] }

[[periferico]]
id = "boa"
motor = "led"
nome = "Repetida"
""")
    cat = perifericos.catalogo()
    erros = "\n".join(cat.erros)
    assert "partido.toml: não é TOML válido" in erros
    for texto in ("'Maiusculas' inválido", "motor 'motor' desconhecido", "categoria 'nada' desconhecida", "não usa cor",
                  "cor 'roxo' desconhecida", "nivel tem de ser 0 ou 1", "periodicos tem de ser", "sem-nome: falta o nome",
                  "duas fichas com o id 'boa'"):
        assert texto in erros, texto
    assert len(cat.erros) == 10
    # As boas entram (a repetida fica com a última) e as do pcbsim continuam lá.
    assert cat.get("boa").nome == "Repetida" and cat.get("led-externo") is not None
    assert cat.get("par-x") is None


def test_reduzir():
    cat = perifericos.catalogo()
    externos = [
        {"id": "A", "tipo": "fonte", "conector": "J1.1", "predefinicao": "fonte-bancada-24v", "nome": "Fonte de bancada 24 V / 3 A",
         "parametros": {"tensao_v": 24.0, "corrente_max_a": 2.0}},
        {"id": "B", "tipo": "sensor", "conector": "J4", "predefinicao": "sht31-0x44", "nome": "Sensor da caixa",
         "parametros": {"endereco": 0x44, "temperatura_c": 22.0, "humidade": 50.0}},
        {"id": "C", "tipo": "led", "conector": "J2.1", "predefinicao": "nao-existe", "parametros": {"cor": "verde"}},
        {"id": "D", "tipo": "botao", "conector": "J2.2", "predefinicao": "led-externo", "parametros": {"premido": False}},
    ]
    r = perifericos.reduzir(externos, cat)
    assert r[0] == {"id": "A", "tipo": "fonte", "conector": "J1.1", "predefinicao": "fonte-bancada-24v", "parametros": {"corrente_max_a": 2.0}}
    assert r[1] == {"id": "B", "tipo": "sensor", "conector": "J4", "predefinicao": "sht31-0x44", "nome": "Sensor da caixa"}
    assert r[2:] == externos[2:]  # ficha que não existe ou de outro tipo: fica tudo
    assert externos[0]["parametros"] == {"tensao_v": 24.0, "corrente_max_a": 2.0}  # não muda a lista de entrada
    assert perifericos.reduzir(None, cat) is None


def test_externo_com_predefinicao(estacao):
    f = estacao / "estacao.pcb_sim"
    _mudar_externo(f, "SHT1", predefinicao="sht31-0x45", nome=None, parametros={"temperatura_c": 30.0})
    _mudar_externo(f, "J1.1", predefinicao="led-externo", tipo=None, parametros=None)
    texto = f.read_text(encoding="utf-8")
    assert 'predefinicao = "sht31-0x45"' in texto and 'predefinicao = "led-externo"' in texto
    _, amb, _ = _amb(f)
    ext = _ext(amb)
    sht = ext["SHT1"].detalhes
    assert (sht["endereco"], sht["temperatura_c"], sht["humidade"]) == (0x45, 30.0, 50.0)
    assert sht["nome"] == "SHT31 / SHT30 (0x45)" and sht["predefinicao"] == "sht31-0x45"
    # Sem tipo no ficheiro, o tipo vem da ficha.
    led = ext["J1.1"]
    assert led.tipo == "led" and led.detalhes["cor"] == "vermelho" and led.gpio == 4
    assert not [a for a in amb.avisos if a.gravidade == "erro"]


def test_ficha_que_nao_existe_ou_de_outro_tipo(estacao):
    f = estacao / "estacao.pcb_sim"
    _mudar_externo(f, "SHT1", predefinicao="sht99")
    _mudar_externo(f, "OLED1", predefinicao="ecra-x", tipo=None)
    _mudar_externo(f, "J1.1", predefinicao="botao-pressao")
    _, amb, _ = _amb(f)
    ext = _ext(amb)
    msgs = [(a.gravidade, a.mensagem) for a in amb.avisos]
    # Com tipo, fica sem a ficha; sem tipo, não entra na simulação.
    assert ext["SHT1"].tipo == "sensor" and ext["SHT1"].detalhes["endereco"] == 0x44
    assert ("erro", "SHT1: não há nenhuma ficha de periférico 'sht99' (pcbsim perifericos mostra o catálogo); fica sem ela.") in msgs
    assert "OLED1" not in ext
    assert any(g == "erro" and m.startswith("OLED1: não há nenhuma ficha") and "não entra na simulação" in m for g, m in msgs)
    # Tipo diferente do da ficha: manda o tipo, sem a ficha.
    assert ext["J1.1"].tipo == "led" and ext["J1.1"].detalhes["cor"] == "verde"
    assert any(g == "aviso" and "a ficha 'botao-pressao' é do tipo botao, não led" in m for g, m in msgs)


def test_ficha_do_projeto_e_erros_do_catalogo_na_verificacao(estacao):
    _ficha(estacao / perifericos.PASTA_PROJETO, "placa.toml", """
[[periferico]]
id = "alimentacao-bancada-3v3"
motor = "fonte"
nome = "Bancada a 3,3 V"
categoria = "alimentacao"
parametros = { tensao_v = 3.3, corrente_max_a = 0.25 }

[[periferico]]
id = "partida"
motor = "fonte"
nome = "x"
parametros = { cor = "verde" }
""")
    f = estacao / "estacao.pcb_sim"
    _mudar_externo(f, "J2", predefinicao="alimentacao-bancada-3v3", nome=None, parametros=None)
    _, amb, _ = _amb(f)
    fonte = _ext(amb)["J2"].detalhes
    assert (fonte["tensao_v"], fonte["corrente_max_a"], fonte["nome"]) == (3.3, 0.25, "Bancada a 3,3 V")
    assert any(a.mensagem.startswith("Biblioteca de periféricos: ") and "partida: o motor fonte não usa cor" in a.mensagem for a in amb.avisos)


def test_editor_janela_catalogo_e_guardar(estacao):
    f = estacao / "estacao.pcb_sim"
    cfg, amb, (nl, sch, pcb, usar, usada) = _amb(f)
    ed = Editor(cfg, nl, sch, pcb, usar, usada, amb)
    est = ed.estado()
    ficha = next(x for x in est["catalogo"] if x["id"] == "sht31-0x45")
    assert ficha["motor"] == "sensor" and ficha["categoria_nome"] == "I2C"
    # Como o "+ Do catálogo" da janela: troca o SHT1 por um com a ficha (e muda a temperatura).
    lista = [e for e in est["externos"] if e["id"] != "SHT1"]
    lista.append({"id": "SENSOR1", "tipo": ficha["motor"], "predefinicao": ficha["id"], "nome": ficha["nome"], "conector": "J4",
                  "ligado": True, "origem": "manual", "parametros": {**ficha["parametros"], "temperatura_c": 25.0}, "_gpio_auto": True})
    amb2 = ed.aplicar(lista)
    s = _ext(amb2)["SENSOR1"].detalhes
    assert (s["endereco"], s["temperatura_c"], s["humidade"]) == (0x45, 25.0, 50.0)
    # No ficheiro só fica o que é diferente da ficha.
    doc = tomllib.loads(f.read_text(encoding="utf-8"))
    e = next(x for x in doc["externo"] if x["id"] == "SENSOR1")
    assert e["predefinicao"] == "sht31-0x45" and "nome" not in e
    assert e["parametros"] == {"temperatura_c": 25.0}
    # Na janela continua a ver-se tudo, e abrir outra vez dá o mesmo.
    est2 = ed.estado()
    e2 = next(x for x in est2["externos"] if x["id"] == "SENSOR1")
    assert e2["nome"] == "SHT31 / SHT30 (0x45)" and e2["parametros"]["endereco"] == 0x45
    _, amb3, _ = _amb(f)
    assert _ext(amb3)["SENSOR1"].detalhes["temperatura_c"] == 25.0
    # externos_atuais (criar, MCP) também não repete a ficha.
    e3 = next(x for x in projeto_sim.externos_atuais(amb3) if x["id"] == "SENSOR1")
    assert e3["predefinicao"] == "sht31-0x45" and e3.get("parametros") == {"temperatura_c": 25.0} and "nome" not in e3


def test_predefinicao_tem_de_ser_texto(tmp_path):
    doc = tomllib.loads((EX / "estacao" / "estacao.pcb_sim").read_text(encoding="utf-8"))
    doc["externo"][0]["predefinicao"] = 3
    with pytest.raises(projeto_sim.ErroPcbSim, match="predefinicao"):
        projeto_sim.de_dict(doc, tmp_path / "x.pcb_sim")


def test_cli_perifericos(estacao, capsys):
    assert main(["perifericos"]) == 0
    out = capsys.readouterr().out
    assert "Alimentação" in out and "fonte-bancada-24v" in out and "endereco = 0x3D" in out and "premido = false" in out
    _ficha(estacao / perifericos.PASTA_PROJETO, "placa.toml", """
[[periferico]]
id = "fonte-da-placa"
motor = "fonte"
nome = "Fonte da placa"
categoria = "alimentacao"
parametros = { tensao_v = 7.0 }
""")
    assert main(["perifericos", str(estacao / "estacao.pcb_sim")]) == 0
    assert "fonte-da-placa" in capsys.readouterr().out
    _ficha(estacao / perifericos.PASTA_PROJETO, "partida.toml", "[[periferico]]\nid = \"x\"\nmotor = \"nada\"\nnome = \"x\"\n")
    assert main(["perifericos", str(estacao)]) == 1
    assert "motor 'nada' desconhecido" in capsys.readouterr().err


def test_mcp_listar_perifericos(estacao):
    nomes = {t["name"] for t in servidor_mcp.tratar({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]}
    assert "listar_perifericos" in nomes
    r = servidor_mcp.tratar({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "listar_perifericos", "arguments": {}}})
    texto = r["result"]["content"][0]["text"]
    assert not r["result"]["isError"]
    assert "`fonte-bancada-24v` (fonte)" in texto and "predefinicao" in texto and "## I2C" in texto
    assert json.dumps({"endereco": 0x45, "temperatura_c": 22.0, "humidade": 50.0}) in texto
    _ficha(estacao / perifericos.PASTA_PROJETO, "placa.toml", """
[[periferico]]
id = "fonte-da-placa"
motor = "fonte"
nome = "Fonte da placa"
categoria = "alimentacao"
parametros = { tensao_v = 7.0 }
""")
    texto = servidor_mcp.t_listar_perifericos({"projeto": str(estacao / "estacao.pcb_sim")})
    assert "`fonte-da-placa` (fonte)" in texto and "ficha do projeto" in texto
    assert "[[periferico]]" in servidor_mcp.t_formato({})
