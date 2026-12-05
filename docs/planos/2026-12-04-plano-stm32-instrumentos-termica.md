# Plano: STM32, instrumentos (multímetro e osciloscópio) e câmara térmica

Data: 2026-12-04 (recriado a 2026-12-05 a partir das decisões da conversa).
Pedido do dono: «estender para aceitar também STM32 de diversos núcleos, adicionar
função osciloscópio, multímetro e câmara térmica (biblioteca de modelos térmicos)».

## 1. Decisões tomadas

| Tema | Decisão |
|---|---|
| Emulador do STM32 | **Renode** como segundo motor, ao lado do QEMU (que continua para o ESP32). Só entra depois de um teste de 1 a 2 dias no Mac (blink no STM32F4, GPIO, passo de 1 ms, tamanho do .NET). Os chips com dois núcleos (H745/H747) ficam num PR à parte. |
| Modelo elétrico do osciloscópio | **Transitório com o ngspice.** Tem de parecer um osciloscópio real: 4 canais, trigger, medições e cursores. O ngspice corre **dentro do PCBSim.app como biblioteca** (libngspice, no mesmo processo), sem programa externo. |
| Modelos SPICE | Os dos fabricantes, guardados com as fichas da biblioteca. Quando o esquemático já tem os campos `Sim.*` do KiCad, usam-se esses. A netlist sai do **cobre** (como o resto da simulação). |
| Câmara térmica | Fichas térmicas TOML **por encapsulamento** (θJA, θJC, área, massa). Potência de cada componente, condução no cobre e no FR4, mapa de cores na vista 3D. |
| Ordem | Instrumentos e térmica primeiro; o teste do Renode prepara-se em paralelo. Um PR por passo. |

## 2. O que está confirmado no código (2026-12-04)

- O modelo elétrico (`eletrico.py`) é DC e nosso (Newton-Raphson). Resolve só o
  circuito ligado a **cada GPIO**, separado, com o pino a 0 e a 1. Não há solução da
  placa inteira, por isso o multímetro ainda não tem de onde ler.
- As fichas da biblioteca só têm parâmetros DC (Vf, hFE, CTR, resistência da bobina).
  **Não há modelos SPICE** no pcbsim.
- `energia.py` já dá a tensão de cada rail, a corrente de cada fonte e regulador e a
  potência dos reguladores: serve de entrada à térmica.
- O QEMU oficial tem só 5 máquinas STM32 e quase nenhuma tem GPIO; por isso o Renode.

## 3. Passos (um PR cada)

### PR 1 — Solução DC da placa inteira
`src/pcbsim/dc.py`: monta todos os elementos simuláveis da placa (os de `eletrico`)
num só circuito, partido em ilhas independentes entre rails, e resolve-o com o estado
atual de cada GPIO (0, 1 ou solto) e as tensões dos rails dadas pela energia.
Sai: tensão de cada net (ou «flutuante»), tensão de cada pino, corrente e potência
de cada componente (resistências, díodos, LEDs, transístores, MOSFETs, bobinas de
relé, reguladores, fusíveis, MCU). Base do multímetro e da térmica.

### PR 2 — Multímetro (V, A, Ω, continuidade)
Na janela (Simular e Preparar): duas pontas que se põem em pads/nets da vista 3D;
modos V DC, A (corrente num componente/ramo), Ω e continuidade (com a placa sem
energia, como um multímetro real: injeta uma corrente de teste). No MCP: ferramenta
`medir` (a IA pode verificar a placa sem simular firmware).

### PR 3 — Fichas térmicas e temperatura por componente
Fichas `[[termico]]` por encapsulamento (`src/pcbsim/biblioteca/termicos/`, e as do
utilizador/projeto como as outras): θJA, θJC, potência máxima. Temperatura de cada
componente = ambiente + P·θJA (primeira aproximação, sem condução entre peças).
Avisos acima da temperatura máxima. Mapa de cores sobre as peças na vista 3D.

### PR 4 — Osciloscópio lógico (GPIO, UART)
Painel com 4 canais (até 8 lógicos), base de tempo, trigger por flanco/nível,
cursores e medições (frequência, período, duty, largura). Lê o rasto de GPIO que o
QEMU já dá (com o tempo virtual do relógio por passos). Descodificador UART.

### PR 12a — ngspice dentro do PCBSim.app
Compilar a libngspice (shared) no `construir.sh` e no workflow do .dmg; ligação por
`ctypes` em `src/pcbsim/spice.py` (`ngSpice_Init`, `ngSpice_Circ`, `ngSpice_Command`,
vetores). Testes saltam se a biblioteca não existir. Sem programa externo.

### Teste do Renode no Mac (em paralelo)
`scripts/teste-renode/`: instala o Renode (portable para macOS), compila um blink
para STM32F4 (PlatformIO, `nucleo_f401re`), corre-o com um `.resc`, mede o passo de
1 ms e o tamanho. Resultado decide a integração.

### Seguintes
- **STM32 no Renode**: `src/pcbsim/renode.py` com a mesma interface do `QemuRunner`
  (GPIO, UART, entradas, relógio por passos). Famílias M0, M3, M4, M7, M33.
  **H745/H747 (dois núcleos) num PR à parte.**
- **Netlist SPICE**: do cobre, com os modelos dos fabricantes e os campos `Sim.*`.
- **Osciloscópio analógico**: canais analógicos pelo transitório do ngspice.
- **Grelha térmica**: condução no cobre e no FR4 (grelha 2D da placa), câmara térmica
  com mapa contínuo.

## 4. Suposições por verificar
- O KiCad embute o ngspice da mesma forma (biblioteca partilhada) — não verificado.
- O Renode corre nativo em Apple Silicon com o pacote portable — verificar no teste.
- Passo de 1 ms no Renode com tempo virtual sincronizado com o pcbsim — verificar.
