/* Cortex-M4 do STM32H745: flash do banco 2, pilha na SRAM1 (no nucleo.c). */
MEMORY { FLASH (rx) : ORIGIN = 0x08100000, LENGTH = 1M }
ENTRY(Reset_Handler)
SECTIONS {
  .isr_vector : { KEEP(*(.isr_vector)) } > FLASH
  .text : { *(.text*) *(.rodata*) } > FLASH
  /DISCARD/ : { *(.data*) *(.bss*) *(.ARM.exidx*) }
}
