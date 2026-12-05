"""Configuração comum dos testes."""

import pytest


@pytest.fixture(autouse=True)
def _casa_isolada(tmp_path_factory, monkeypatch):
    """Os testes nunca escrevem no ~/.pcbsim de quem os corre (espaço de trabalho,
    índice de componentes, fichas do utilizador) nem no ~/Documents/pcbsim-placas."""
    monkeypatch.setenv("PCBSIM_CASA", str(tmp_path_factory.mktemp("casa")))
    monkeypatch.setenv("PCBSIM_ESPACO", str(tmp_path_factory.mktemp("espaco")))
