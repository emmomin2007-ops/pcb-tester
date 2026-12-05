# Teste do Renode no Mac

Antes de o Renode entrar no pcbsim como segundo motor (para os STM32, ao lado do QEMU
que fica para o ESP32), este teste responde no teu Mac a quatro perguntas do plano
(`docs/planos/2026-12-04-plano-stm32-instrumentos-termica.md`):

1. O Renode corre nativo no Mac (Apple Silicon)? Que versão e quanto ocupa com o .NET?
2. Um blink para o STM32F4 compilado com o PlatformIO arranca e o LED do PD12 muda?
3. Dá para andar em passos de 1 ms de tempo virtual (`emulation RunFor`), como o relógio
   por passos do QEMU, e quanto custa cada passo em tempo real?
4. A UART chega cá fora?

## Como correr

1. Instala o Renode: descarrega o `renode_<versão>.dmg` da página
   https://github.com/renode/renode/releases e arrasta-o para Aplicações. Se o macOS
   o bloquear: `xattr -dr com.apple.quarantine /Applications/Renode.app`.
2. No clone do repositório:

   ```sh
   python3 scripts/teste-renode/teste_renode.py
   ```

   Na primeira vez o PlatformIO descarrega a plataforma `ststm32` e o core Arduino
   do STM32 (uns minutos). O workspace do PlatformIO fica em `~/.pcbsim/teste-renode/pio`.
3. Manda-me o `~/.pcbsim/teste-renode/relatorio.json` (e o `renode.log`, se der erro).

Opções: `--passos 5000` (mais tempo virtual), `--sem-compilar --elf <firmware.elf>`,
`RENODE=<caminho>` se o Renode não estiver em `/Applications`.

## O que o relatório diz

| Campo | O que é | Bom sinal |
|---|---|---|
| `versao`, `tamanho` | versão do Renode e espaço da app | — |
| `arranque_s` | até o monitor responder | < 10 s |
| `led_periodo_virtual_ms` | período do LED em tempo virtual | 500 ms (o firmware muda-o a cada 250 ms) |
| `passo_medio_ms` / `passo_max_ms` | custo real de cada passo de 1 ms (RunFor + ler o LED) | < 5 ms para correr perto do tempo real |
| `corrida_2s_real_s` | 2 s virtuais de uma vez | perto de 2 s ou menos |
| `uart`, `uart_saida` | saída da série | linhas "blink N" |

Com isto decide-se a integração: `src/pcbsim/renode.py` com a mesma interface do
`QemuRunner` (GPIO, UART, entradas, relógio por passos).
