/* Cortex-M7 do STM32H745: flash do banco 1, pilha na DTCM (no nucleo.c). */
MEMORY { FLASH (rx) : ORIGIN = 0x08000000, LENGTH = 1M }
ENTRY(Reset_Handler)
SECTIONS {
  .isr_vector : { KEEP(*(.isr_vector)) } > FLASH
  .text : { *(.text*) *(.rodata*) } > FLASH
  /DISCARD/ : { *(.data*) *(.bss*) *(.ARM.exidx*) }
}
