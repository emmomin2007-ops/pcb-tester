"""Caminhos nos comandos do monitor do Renode: com espaços e acentos (a pasta do utilizador
no Windows tem-nos muitas vezes) e com as barras do Windows.

O teste com o Renode a sério corre como o do test_renode.py: com PCBSIM_RENODE_ELF e o Renode."""

import os
import shutil
import tempfile
import time

import pytest

from pcbsim import renode

_ELF = os.environ.get("PCBSIM_RENODE_ELF")


def test_cada_espaco_leva_uma_barra():
    assert renode._c("/tmp/pcbsim-renode-x/com-adc.repl") == "/tmp/pcbsim-renode-x/com-adc.repl"
    assert renode._c("platforms/cpus/stm32f4.repl") == "platforms/cpus/stm32f4.repl"
    assert renode._c("/Users/ana silva/placa nova.elf") == "/Users/ana\\ silva/placa\\ nova.elf"
    assert renode._c("C:\\Users\\Ana Silva\\placa.elf") == "C:\\Users\\Ana\\ Silva\\placa.elf"


@pytest.mark.skipif(not _ELF or renode.encontrar() is None, reason="sem PCBSIM_RENODE_ELF ou sem o Renode")
def test_renode_a_serio_com_espacos_e_acentos_nos_caminhos(tmp_path, monkeypatch):
    pasta = tmp_path / "Ana Sílvia" / "placa nova"
    pasta.mkdir(parents=True)
    elf = pasta / "blink f4.elf"
    shutil.copy(_ELF, elf)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "Ana Sílvia"))  # os ficheiros temporários também
    monkeypatch.setenv("PCBSIM_ATALHOS", str(tmp_path / "atalhos"))  # Windows: onde ficam os caminhos só com ASCII
    linhas, mud = [], []
    r = renode.RenodeRunner(elf, "stm32f4", [3 * 16 + 12], on_serial=linhas.append, on_gpio=lambda st, g, n: mud.append((g, n)))
    assert " " in str(r._dir) and " " in str(r.elf)
    r.start()  # a plataforma (.repl) e o firmware carregam-se de pastas com espaços
    try:
        assert "usart2" in r.uarts  # e a série escreve-se num ficheiro de uma pasta com espaços
        for _ in range(700):
            assert r.avancar()
        fim = time.monotonic() + 10
        while not any("blink" in linha for linha in linhas) and time.monotonic() < fim:
            time.sleep(0.05)
        assert any("blink" in linha for linha in linhas), linhas
        assert (60, 1) in mud  # o LED do PD12 acendeu
    finally:
        r.stop()
