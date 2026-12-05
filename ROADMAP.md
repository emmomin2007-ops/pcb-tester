# Roadmap

O que já existe, o que está a ser feito e o que fica para depois. As prioridades
podem mudar; para propor algo, abre uma issue. As marcadas com **ajuda bem-vinda**
são boas para quem quer contribuir.

## Feito

- Importação de projetos KiCad (esquemático e PCB) e ligações calculadas a partir do
  **cobre** da PCB, com a verificação contra o esquemático.
- Firmware real do **ESP32** e do **ESP32-S3** no QEMU da Espressif, compilado com o
  PlatformIO ou o arduino-cli.
- Patch ao QEMU: entradas e interrupções de GPIO, ADC, I2C (ecrã SSD1306, sensor
  SHT3x), SPI com o AMC131M03, CAN (TWAI) e USB-Serial-JTAG no S3.
- Relógio por passos de tempo virtual e modo determinístico.
- Modelo elétrico DC por peça (fichas TOML), energia (rails, reguladores, baterias,
  brownout) e solução DC da placa inteira.
- Multímetro (V, A, Ω, continuidade, díodo) na janela e no MCP.
- Janela nativa com a PCB em 3D e os modelos 3D do KiCad; separadores Início,
  Preparar e Simular; app do macOS (.dmg).
- Formato `.pcb_sim` e servidor MCP para a IA preparar a simulação.

## Em curso: instrumentos e térmica

Plano em [docs/planos/2026-12-04-plano-stm32-instrumentos-termica.md](docs/planos/2026-12-04-plano-stm32-instrumentos-termica.md).

- Fichas térmicas por encapsulamento e temperatura de cada componente, com mapa de
  cores na vista 3D.
- Osciloscópio lógico (GPIO, UART) com trigger, cursores e medições.
- ngspice dentro da app, para o osciloscópio analógico (transitório) com os modelos
  SPICE dos fabricantes.

## A seguir

- **STM32** num segundo motor (Renode), começando pelos Cortex-M0/M3/M4/M7/M33; os
  chips de dois núcleos à parte.
- Grelha térmica (condução no cobre e no FR4).

## Mais tarde / ideias

- **Suporte a Linux** (app e QEMU com o patch). *Ajuda bem-vinda.*
- Outros chips da Espressif (ESP32-C3, C6...), dependendo do que o QEMU da Espressif
  suporta. *Ajuda bem-vinda.*
- Mais periféricos no catálogo e mais fichas de peças na biblioteca. *Ajuda bem-vinda.*
- Importação de outros formatos (Altium, Eagle, EasyEDA).
- Verificação de distâncias de isolamento (clearance/creepage) entre alta e baixa tensão.
- README e documentação completos em inglês. *Ajuda bem-vinda.*

## Fora do âmbito (por agora)

- Wi-Fi e Bluetooth.
- Simulação durante a qual a IA intervém: a IA só prepara o ambiente.
