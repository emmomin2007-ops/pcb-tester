# Como contribuir

Obrigado pelo interesse no pcb-tester (`pcbsim`). Toda a ajuda conta: relatar um
erro, juntar uma ficha de peça ou de periférico, um exemplo de placa, testes ou
código.

> *English:* contributions in English are welcome too. The code, comments and
> docs are in European Portuguese, but issues and PRs can be written in English.

## Antes de começar

- Procura nas [issues](https://github.com/rafaelandresmaio2005-ui/pcb-tester/issues)
  se o assunto já existe. As marcadas com `good first issue` são um bom ponto de partida.
- Para uma alteração grande (um MCU novo, um motor de simulação, mudar o formato
  `.pcb_sim`), abre primeiro uma issue para combinarmos a abordagem.
- Lê o [README](README.md) e o [ROADMAP](ROADMAP.md) para perceber o que existe e o
  que vem a seguir.

## Preparar o ambiente

O pcbsim é Python 3.11+. A app e o QEMU com o patch só estão preparados para macOS
(Apple Silicon), mas a maior parte do código e dos testes corre em qualquer sistema
(o CI corre em Linux).

```sh
git clone https://github.com/rafaelandresmaio2005-ui/pcb-tester.git
cd pcb-tester
python3 -m venv ~/.venvs/pcb-tester && source ~/.venvs/pcb-tester/bin/activate
pip install -e '.[dev]'          # junta '[firmware,dev]' para compilar firmware com o PlatformIO
```

No Mac, para simular firmware a sério, segue também "Instalar no Mac" no README
(`pcbsim instalar-qemu --compilar` compila o QEMU com o patch do pcbsim).

## Correr os testes

```sh
pytest                     # todos os que o teu sistema consegue correr
pytest tests/test_cobre.py # só um ficheiro
```

Os testes que precisam do QEMU ou do `kicad-cli` são saltados quando essas
ferramentas não existem. Para correr os do patch do QEMU:

```sh
PCBSIM_QEMU_ENTRADAS=~/.pcbsim/qemu-pcbsim/bin/qemu-system-xtensa pytest
```

Os testes isolam o `~/.pcbsim` numa pasta temporária (`PCBSIM_CASA`, em
`tests/conftest.py`), por isso não mexem nos teus projetos.

## Convenções

- **Língua:** o código (nomes, comentários), as mensagens e a documentação estão em
  português de Portugal. Mantém o mesmo estilo nos ficheiros que alterares.
- **A simulação usa o cobre da PCB**, não o esquemático (`src/pcbsim/cobre.py`): é
  essa a ideia do projeto. Não acrescentes atalhos que ignorem as pistas.
- **A simulação nunca chama a IA.** A IA só prepara o ambiente pelo servidor MCP.
- **Peças e periféricos** são fichas TOML: peças em `src/pcbsim/biblioteca/`
  (formato no `LEIA-ME.md` dessa pasta), periféricos em
  `src/pcbsim/biblioteca/perifericos/`. Uma ficha nova vem com os valores da
  datasheet e o link para ela.
- **Patch do QEMU** (`src/pcbsim/qemu_patches/`): é código do QEMU e fica sob
  GPL-2.0-or-later. Um modelo novo leva teste por qtest (ver `tests/test_qemu_s3.py`).
- Sem dependências novas sem falar primeiro numa issue; o servidor MCP, por
  exemplo, não tem nenhuma de propósito.

## Abrir um pull request

1. Faz fork e cria um branch a partir de `main`.
2. Faz a alteração com testes (`tests/test_<módulo>.py`) e confirma que o `pytest` passa.
3. Se mudares o comportamento visível, atualiza o README ou o documento em `docs/`.
4. Abre o PR e preenche o modelo: o que muda, porquê, e como testaste. Se usaste o Mac
   (QEMU com o patch, app), diz o que correste lá.
5. O GitHub Actions corre os testes em Linux com Python 3.11 e 3.14; o PR tem de ficar verde.

PRs pequenos e com um só objetivo são revistos mais depressa.

## Relatar um erro

Usa o modelo **Erro** das issues. Ajuda muito juntar a versão (`pcbsim --version` ou
o commit), o sistema, o comando ou passo na janela, o que esperavas e o que
aconteceu, e, se puderes, o projeto KiCad e o firmware mínimos que mostram o erro.

## Licença

Ao contribuir, aceitas que a tua contribuição fica sob a licença do projeto,
[AGPL-3.0-or-later](LICENSE) (ou GPL-2.0-or-later, no patch do QEMU).

## Código de conduta

Este projeto segue o [Código de Conduta](CODE_OF_CONDUCT.md). Ao participar, aceitas
cumpri-lo.
