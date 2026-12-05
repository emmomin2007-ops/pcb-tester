# Teste do STM32H745/H747 (dois núcleos) no Renode

O Renode traz o `stm32h747.repl` só com o Cortex-M7. Antes de o pcbsim simular placas
com o H745/H747 (M7 + M4), este teste responde no teu Mac:

1. O Renode aceita a plataforma com um Cortex-M4 a mais, com o seu NVIC? Qual das
   variantes da `.repl` (`por_nucleo`, `por_nucleo_id`, `so_m4`) funciona?
2. Os dois firmwares (um ELF por núcleo) arrancam e cada um tem o seu SysTick?
3. Os LEDs dos dois núcleos (PB0 do M7, PE1 do M4) mudam a cada 250 ms virtuais?
4. Quanto custa um passo de 1 ms com os dois núcleos?

O firmware (`firmware/src/nucleo.c`) não usa HAL nem framework: só registos. Assim o
teste não depende da sincronização de arranque do CubeMX (HSEM, D2CKRDY), que fica para
depois de saber que os dois núcleos correm. Cada núcleo escreve um registo de
diagnóstico na SRAM4 (marca, CPUID, interrupções do SysTick, voltas, mudanças do LED).

## Como correr

Precisa do Renode (ver `scripts/teste-renode/LEIA-ME.md`) e do PlatformIO. No clone do
repositório:

```sh
python3 scripts/teste-renode-h745/teste_h745.py
```

Manda-me o `~/.pcbsim/teste-renode-h745/relatorio.json` (e os `renode-*.log`, se der erro).

## Bom sinal

- `diag.cm7.cpuid` ≈ `0x411fc27x` (Cortex-M7) e `diag.cm4.cpuid` ≈ `0x410fc24x` (Cortex-M4).
- `diag.*.systick` perto de 1000 por cada 1000 passos.
- `led_meio_periodo_ms` perto de 250 para os dois.

Se o `cpuid` for igual nos dois ou o SysTick do M4 não contar, o M4 está a ver o NVIC do
M7 (registo global por cima do registo por núcleo).
