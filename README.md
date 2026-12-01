# pcb-tester

Simulador de PCBs com o firmware real do MCU. Importa o esquemático, compila o
projeto do microcontrolador, corre-o num emulador e mostra o estado de cada
periférico numa bancada virtual. A IA só prepara o ambiente (fase 1, via MCP);
a simulação corre sem IA.

Plano completo: https://claude.ai/artifact/WwpER242BZ8ugm4CEXf3dP

## Estado: fase 0 (prova técnica)

Objetivo: o LED do esquemático pisca com o código real, no Mac.

| Peça | Onde está | Como funciona |
| --- | --- | --- |
| Importação KiCad | `src/pcbsim/kicad.py` | Usa o `kicad-cli` se o KiCad estiver instalado; senão, um leitor próprio do `.kicad_sch` (uma folha) calcula as nets a partir de fios, etiquetas e símbolos de alimentação |
| Modelo interno | `src/pcbsim/netlist.py` | Componentes, pinos e nets; todos os formatos convertem para isto |
| Análise da placa | `src/pcbsim/board.py` | Encontra o ESP32, mapeia pinos para GPIO, encontra LEDs (diretos ou com resistência em série) e gera avisos (LED sem resistência, GPIO só-entrada, pinos de strapping) |
| Firmware | `src/pcbsim/firmware.py` | `pio run` + metadados do PlatformIO para juntar bootloader, partições e aplicação numa flash de 4 MB |
| Emulador | `src/pcbsim/qemu.py` | QEMU da Espressif (`-machine esp32`). O estado dos GPIO é reconstruído a partir do rasto de escritas MMIO (`-trace memory_region_ops_write`), porque o modelo de GPIO do ESP32 clássico no QEMU não guarda as saídas |
| Simulação | `src/pcbsim/sim.py` | Liga os GPIO aos modelos de periféricos (LED, por agora) e emite eventos |
| Bancada | `src/pcbsim/server.py`, `src/pcbsim/ui/index.html` | Página local com um cartão por periférico, avisos e monitor série |

Exemplo: `examples/blink/` tem um esquemático (ESP32-WROOM-32, R1 de 330 Ω, LED
vermelho no GPIO2) e o sketch Arduino que o faz piscar.

## Instalar no Mac

Atalho: `./scripts/instalar-mac.sh` faz os passos abaixo.

```sh
brew install libgcrypt glib pixman sdl2 libslirp   # bibliotecas do QEMU
python3 -m venv .venv && source .venv/bin/activate
pip install -e '.[firmware,dev]'                   # pcbsim + PlatformIO + pytest + graphify
pcbsim instalar-qemu                               # QEMU da Espressif em ~/.pcbsim/qemu
pcbsim verificar
```

Se aparecer `No module named 'pcbsim'`: o macOS marcou o ficheiro `.pth` do venv
como oculto e o Python 3.13+ ignora-o. Corrige com
`chflags nohidden .venv/lib/python3*/site-packages/*.pth`.

O KiCad 7+ é opcional: se estiver em `/Applications/KiCad`, o `kicad-cli` é
usado automaticamente.

## Usar

```sh
pcbsim importar examples/blink/blink.kicad_sch      # ver o que foi reconhecido
pcbsim simular examples/blink                       # compila, corre e abre a bancada
pcbsim simular examples/blink --sem-interface --duracao 10 --esperar-transicoes 4
```

A primeira compilação demora (o PlatformIO descarrega o toolchain do ESP32).

## Desenvolvimento

```sh
pytest                       # testes
graphify update .            # grafo do código em graphify-out/ (sem IA)
graphify god-nodes           # módulos mais ligados
```

`graphify-out/` não vai para o git; gera-se localmente.

## Limitações conhecidas da fase 0

- Leitor próprio de KiCad: só esquemáticos de uma folha (com o KiCad instalado,
  projetos hierárquicos funcionam via `kicad-cli`).
- Só saídas digitais: o QEMU ainda não recebe entradas (botões, sensores). Para
  isso vamos precisar de um canal de GPIO próprio no QEMU (fase 1).
- Só ESP32 clássico, sem Wi-Fi nem Bluetooth.
- A interface é uma página local no browser; a app macOS vem depois.
