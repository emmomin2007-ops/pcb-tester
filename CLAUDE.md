# pcb-tester

Simulador de PCBs (uso interno, macOS primeiro). Plano: https://claude.ai/artifact/WwpER242BZ8ugm4CEXf3dP

- O dono escreve em português de Portugal: código, mensagens e documentação em PT-PT.
- A IA só configura o ambiente (fase 1, via ferramentas MCP expostas pelo pcbsim); a simulação nunca chama a IA.
- MCU: ESP32 clássico e ESP32-S3 (`-machine esp32s3`) no QEMU da Espressif, sem Wi-Fi/BT. Firmware compilado com PlatformIO. No S3 há saídas e entradas por GPIO (o patch põe os offsets do GPIO_IN/IN1 em `hw/xtensa/esp32s3.c`); No S3 o patch também tem o ADC (bloco SENS, calibração no eFuse que o pcbsim gera em `qemu.efuse_s3`), o GP-SPI2 com um AMC131M03 (`hw/xtensa/pcbsim_spi2.c`) um nó CAN no barramento do TWAI (`hw/xtensa/pcbsim_can.c`) e a porta série do USB-Serial-JTAG (`hw/xtensa/pcbsim_usbjtag.c`, ligada com `-chardev socket,id=pcbsim-usb`); o sistema de tração da pré-carga está em `src/pcbsim/precarga.py`. Interrupções de GPIO e I2C no S3 ainda não. A família vem de `board.FAMILIAS` / `qemu.MAQUINAS`.
- Testes: `pytest` (os testes de QEMU e kicad-cli são saltados se as ferramentas não existirem). O GitHub Actions (`.github/workflows/testes.yml`) corre os restantes em Linux com Python 3.11 e 3.14.
- Versão do patch: `pcbsim instalar-qemu --compilar` grava o SHA-256 do patch em `<prefixo>/share/pcbsim-patch.sha256` (`qemu.marca_patch`); `qemu.aviso_patch` avisa no `verificar` e no `simular` quando o QEMU não corresponde ao patch do código. O `construir.sh` copia a marca para dentro da app.
- Grafo do código: `graphify update .` (sem IA), saída em `graphify-out/` (ignorado no git).
- O QEMU oficial não guarda as saídas GPIO do ESP32 clássico; lemos o rasto `memory_region_ops_write` (ver `src/pcbsim/qemu.py`). Para entradas há um patch nosso ao QEMU (`src/pcbsim/qemu_patches/`, `pcbsim instalar-qemu --compilar`): propriedades `pcbsim-in`/`pcbsim-mask`(/`1`) e `pcbsim-adc` ("GPIO=mV,...") no esp32.gpio, mudadas por QMP; o patch também faz as interrupções de GPIO (fonte 22 da intmatrix), o bloco SENS (ADC em modo RTC) e dois módulos I2C no I2C0 (`hw/xtensa/pcbsim_i2c.c`: ecrã SSD1306 e sensor SHT3x, em `/machine/soc/pcbsim-ecra|sensor`, ativos só quando a placa os tem). O QEMU arranca com `-S` e só corre depois de pôr os níveis. Testes do patch por qtest em `tests/test_qemu_interrupcoes.py` (`PCBSIM_QEMU_ENTRADAS=<qemu>`).
- Interface: janela nativa (pywebview) com a PCB em 3D (three.js vendorizado em `src/pcbsim/ui/vendor`); periféricos externos só no painel lateral. Nada de browser.
- A simulação usa as ligações do cobre da PCB (`src/pcbsim/cobre.py`), não as do esquemático: é para testar a placa como vai ser fabricada (decisão do dono).
- Peças: fichas TOML em `src/pcbsim/biblioteca/` (formato no LEIA-ME.md); o modelo elétrico DC está em `src/pcbsim/eletrico.py`. A IA só escreve fichas de peças que não estão na biblioteca.
- Periféricos externos: catálogo de fichas `[[periferico]]` em `src/pcbsim/biblioteca/perifericos/` (+ `~/.pcbsim/biblioteca/perifericos/` e `<projeto>/pcbsim-biblioteca/perifericos/`), lidas por `src/pcbsim/perifericos.py`. Uma ficha é uma predefinição de um tipo que já existe (`projeto_sim.TIPOS`), usada no `[[externo]]` com `predefinicao = "<id>"`; o `guardar` só escreve o que difere da ficha (`perifericos.reduzir`). Fichas de uma placa concreta (ex.: EV02) não vão para o pcbsim.
- Modelos 3D: os do KiCad (`src/pcbsim/modelos3d.py`: projeto, instalação, cache `~/.pcbsim/modelos3d`, biblioteca oficial só STEP); o STEP é lido na janela com occt-import-js num worker.
- Energia: `src/pcbsim/energia.py` (consumo por rail a partir de `eletrico.Resultado.consumo`, reguladores com queda pela corrente, baterias com curva de lítio, brownout = `hold_reset`). Corre numa thread da `Simulacao` a cada 0,25 s.
- Servidor MCP: `pcbsim mcp` (`src/pcbsim/servidor_mcp.py`, stdio sem dependências; `--instalar` para o Claude Desktop). É a única via da IA: inspecionar a placa, ver o catálogo de periféricos (`listar_perifericos`), ler/validar/escrever o `.pcb_sim`.
- App do macOS: `empacotar/mac/construir.sh` gera o PCBSim.app e o .dmg (Python, QEMU com o patch e arduino-cli lá dentro; toolchains fora); arranque em `src/pcbsim/app_mac.py`, ver `docs/app-mac.md`.
- Interface com código do OrcaSlicer (AGPL-3.0) em `src/pcbsim/ui/orca/` (ver `ORIGEM.md` lá): a página Início é a do OrcaSlicer ligada ao pcbsim por `ui/ponte.js`; barra de separadores e cores em `ui/barra.css`; tema escuro/claro com `data-tema` no `<html>` (posto pelo servidor, `estaticos.com_tema`). Ficheiros servidos só pela lista de `src/pcbsim/estaticos.py`.
- Projetos: janela Início (`pcbsim inicio`, `src/pcbsim/inicio.py` + `ui/inicio.*`) e espaço de trabalho em `src/pcbsim/espaco.py` (índice `~/.pcbsim/espaco.json`; projetos importados do KiCad em `~/Documents/pcbsim-placas/<id>/`, nunca escreve na pasta do KiCad nem do firmware; `placas` em lista para o multi-placa). Ver `docs/app-projetos.md`.
- Projeto de simulação: ficheiro `.pcb_sim` (TOML, `src/pcbsim/projeto_sim.py`, formato em `docs/formato-pcb_sim.md`). A IA escreve-o; o utilizador edita as entradas/saídas na janela e guarda no mesmo ficheiro. Os `[[externo]]` nunca mudam as pistas: GPIO/nível só ficam no ficheiro quando mudados à mão.

## graphify

This project has a knowledge graph at graphify-out/ with god nodes, community structure, and cross-file relationships.

Instalar e gerar (o grafo não vai para o git, `graphify-out/` está no .gitignore): `pip install -e '.[dev]'`, depois `graphify extract . --code-only && graphify cluster-only . --no-label`. Pastas ignoradas em `.graphifyignore` (vendor JS e modelos 3D).

Rules:
- When graphify-out/graph.json exists, run `graphify query "<question>"` before your first grep, search or source-file read for a codebase question, and put this rule in every subagent prompt that explores code. Read raw files only for lines the graph or an earlier read already located. Use `graphify path "<A>" "<B>"` for relationships and `graphify explain "<concept>"` for focused concepts. When the answer is under a Markdown heading, `graphify section "<heading>"` prints that section's text, so the .md need not be opened. These return a scoped subgraph, usually much smaller than GRAPH_REPORT.md or raw grep output.
- If graphify-out/wiki/index.md exists, use it for broad navigation instead of raw source browsing.
- Read graphify-out/GRAPH_REPORT.md only for broad architecture review or when query/path/explain do not surface enough context.
- After modifying code, run `graphify update .` to keep the graph current (AST-only, no API cost).
- A committed graphify-out/graph.json is rewritten whole on every build, so a large diff to it in a pull request is expected. Do not flag it as churn or suggest skipping the graph rebuild or its hooks.
