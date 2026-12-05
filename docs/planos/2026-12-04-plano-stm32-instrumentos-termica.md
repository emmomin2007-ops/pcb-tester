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
| Simulação conjunta (2026-12-05) | O pcbsim é **um só simulador de firmware e elétrico**: em cada passo do relógio o firmware anda (QEMU ou Renode), os GPIO entram no circuito como fontes com a resistência de saída do pino, o circuito da placa inteira resolve-se até esse instante e as tensões nos pinos de entrada voltam ao MCU (nível lógico pelos limiares VIL/VIH, mV no ADC). LEDs, relés, buzzers e o resto mostram o que o circuito diz, não o que o GPIO diz. |
| Placas sem MCU (2026-12-05) | Têm de simular: o mesmo ciclo, sem o passo do firmware. Entradas (botões, interruptores, potenciómetros, fontes nos conectores) e saídas (LEDs, relés, cargas) saem do circuito. |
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

### Simulação conjunta firmware + elétrica (pedido de 2026-12-05)
Um só ciclo por passo do relógio (`Simulacao._ciclo`):

1. o firmware anda um passo (QEMU para o ESP32, Renode para o STM32; nada nas placas sem MCU);
2. os GPIO de saída entram no circuito como fontes com a resistência do pino (`_gpio_drive`);
3. o circuito resolve-se: DC em cada passo (`dc.py`, já existe) e, quando há peças
   dinâmicas (condensadores, bobinas, 555, osciladores), o transitório do ngspice até
   ao fim do passo, com os GPIO como fontes externas (`EXTERNAL` + `GetVSRCData` da
   libngspice) e o ngspice parado em cada fronteira de passo;
4. as tensões nos pinos de entrada voltam ao MCU: nível lógico com os limiares da
   ficha do MCU (VIL/VIH, com histerese) por `pcbsim-in`, e mV no ADC por `pcbsim-adc`;
5. o estado visível (LED aceso, relé fechado, buzzer) e os instrumentos (multímetro,
   osciloscópio, câmara térmica) leem a mesma solução.

Os contactos dos relés e os botões/interruptores são interruptores do circuito
(resistência de contacto fechados, aberto = sem ligação); a bobina do relé fecha-os
pela corrente (com a corrente de operação/libertação da ficha), por isso uma pista
em falta corta a cadeia inteira como na placa real.

**Placas sem MCU**: `board.analyse` deixa de parar sem ESP32: monta o ambiente com as
entradas e saídas encontradas pelo circuito (botões, interruptores, potenciómetros,
LEDs, relés, fontes nos conectores) e `Simulacao` corre com um relógio sem QEMU.
`pcbsim simular`/`verificar` e a janela aceitam a placa; o separador Simular arranca
sem compilar.

PRs, por esta ordem:
- **PR A — Placas sem MCU e circuito no ciclo**: interruptores no `eletrico`, contactos
  de relé pela corrente da bobina, saídas pelo circuito, relógio sem QEMU, janela/CLI/MCP.
- **PR B — Entradas do MCU pelo circuito**: as tensões dos pinos de entrada (DC) dão o
  nível lógico e o ADC em cada passo (em vez do nível escolhido no cartão).
- **PR C — Netlist SPICE do cobre** com os modelos dos fabricantes e os campos `Sim.*`.
- **PR D — Co-simulação com o ngspice**: transitório por passos com os GPIO como fontes
  externas; osciloscópio analógico.
  *Feito (2026-12-05, `cosim.py`):* o `.tran` corre no fio de fundo da libngspice e fica
  preso em `GetSyncData` no fim de cada passo (sem comandos por passo; com `save none` a
  memória não cresce: medido, 20 MB estáveis em 8000 passos). Os GPIO, botões e conectores
  são fontes `external`. Só corre com o osciloscópio a pedir canais `V:<net>`; nesse tempo
  as entradas do MCU leem a tensão do ngspice. Limites: os GPIO mudam no fim de cada passo
  do relógio (o rasto do QEMU não traz o instante da escrita); os rails ficam na tensão
  nominal (a descarga da bateria não entra no ngspice); passo máximo de 10 µs. Custo medido
  no Linux da cloud: ~3 s do computador por 1 s simulado (blink e relés de 4 canais).

### Seguintes
- **STM32 no Renode**: `src/pcbsim/renode.py` com a mesma interface do `QemuRunner`
  (GPIO, UART, entradas, relógio por passos). Famílias M0, M3, M4, M7, M33.
  **H745/H747 (dois núcleos) num PR à parte.**
  *Feito em código, por testar no Mac (2026-12-05):* o Renode (v1.17) traz o
  `stm32h747.repl` só com o Cortex-M7 (o `stm32h7.repl` já tem o HSEM). Junta-se um
  Cortex-M4 com o seu NVIC registado só para ele (`Bus.BusPointRegistration` com `cpu:`),
  e o NVIC do M7 passa a ser só do M7, porque um registo global tapa os por núcleo. O
  teste `scripts/teste-renode-h745/teste_h745.py` experimenta três variantes da `.repl` e
  diz qual funciona (CPUID e SysTick diferentes nos dois núcleos, LEDs PB0 e PE1). Fica
  para depois: a sincronização de arranque do CubeMX (HSEM, D2CKRDY) e projetos do
  STM32CubeIDE (não PlatformIO).
- **Grelha térmica**: condução no cobre e no FR4 (grelha 2D da placa), câmara térmica
  com mapa contínuo.
  *Feito (2026-12-05, `grelha_termica.py`):* células de 0,5 mm ou mais (≤ 12 000), k do FR4
  0,81 W/(m·K) no plano, cobre 385 W/(m·K) com a espessura do stackup (0,035 mm sem ele),
  h = 10 W/(m²·K) por face (suposição: convecção natural + radiação). Validado contra a
  aleta infinita (ΔT0 = P / (w·√(2·h·k·t)), erro < 5 %) e o balanço de energia. Na placa
  de relés de 4 canais com 2 relés ligados, a bobina K1 passa de 45,6 °C (sozinha) para
  ~52 °C. Pessimista: a potência entra toda na placa. STM32 no Renode feito antes (commit local).

## 4. Suposições por verificar
- O KiCad embute o ngspice da mesma forma (biblioteca partilhada) — não verificado.
- O Renode corre nativo em Apple Silicon com o pacote portable — verificar no teste.
- Passo de 1 ms no Renode com tempo virtual sincronizado com o pcbsim — verificar.
