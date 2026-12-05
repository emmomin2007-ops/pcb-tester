/* Teste do STM32H745 com dois núcleos no Renode (sem HAL nem framework).
 *
 * O mesmo ficheiro dá os dois firmwares: NUCLEO=7 (Cortex-M7, flash 0x08000000) e
 * NUCLEO=4 (Cortex-M4, flash 0x08100000). Cada núcleo:
 *   - liga o SysTick a 1 kHz (RELOGIO_HZ / 1000) e conta as interrupções;
 *   - muda um LED a cada 250 ms: M7 no PB0 (LD1 da Nucleo-H745ZI-Q), M4 no PE1 (LD2);
 *   - escreve um registo de diagnóstico na SRAM4 (0x38000000, partilhada pelos dois):
 *     [0] marca 0xC0DE0007 / 0xC0DE0004, [1] CPUID (SCB 0xE000ED00),
 *     [2] interrupções do SysTick, [3] voltas ao ciclo principal, [4] mudanças do LED.
 * Assim o teste vê se os dois correm, se cada um tem o seu NVIC/SysTick (o CPUID e as
 * contagens têm de ser diferentes) e se os GPIOs dos dois chegam ao Renode.
 */
#include <stdint.h>

#define REG(a) (*(volatile uint32_t *)(a))

#if NUCLEO == 7
#define RELOGIO_HZ 480000000u
#define DIAG 0x38000000u
#define MARCA 0xC0DE0007u
#define GPIO 0x58020400u /* GPIOB */
#define PINO 0
#define RCC_BIT (1u << 1)
#define PILHA 0x20020000u /* fim da DTCM */
#else
#define RELOGIO_HZ 240000000u
#define DIAG 0x38000100u
#define MARCA 0xC0DE0004u
#define GPIO 0x58021000u /* GPIOE */
#define PINO 1
#define RCC_BIT (1u << 4)
#define PILHA 0x30020000u /* fim da SRAM1 (domínio D2) */
#endif

#define RCC_AHB4ENR 0x580244E0u
#define SYST_CSR 0xE000E010u
#define SYST_RVR 0xE000E014u
#define SYST_CVR 0xE000E018u
#define CPUID 0xE000ED00u

static volatile uint32_t *const diag = (volatile uint32_t *)DIAG;

void SysTick_Handler(void) {
    uint32_t n = ++diag[2];
    if (n % 250u == 0) {
        REG(GPIO + 0x14) ^= 1u << PINO; /* ODR */
        diag[4]++;
    }
}

void Reset_Handler(void) {
    diag[0] = MARCA;
    diag[1] = REG(CPUID);
    diag[2] = diag[3] = diag[4] = 0;
    REG(RCC_AHB4ENR) |= RCC_BIT;
    REG(GPIO + 0x00) = (REG(GPIO + 0x00) & ~(3u << (2 * PINO))) | (1u << (2 * PINO)); /* MODER: saída */
    REG(SYST_RVR) = RELOGIO_HZ / 1000u - 1u;
    REG(SYST_CVR) = 0;
    REG(SYST_CSR) = 7; /* relógio do núcleo, interrupção, ligado */
    for (;;) {
        diag[3]++;
        __asm volatile("wfi");
    }
}

static void Parado(void) {
    for (;;) {
    }
}

/* Tabela de vetores: pilha, reset, NMI, HardFault, ..., SysTick (15). */
__attribute__((section(".isr_vector"), used)) void (*const vetores[16])(void) = {
    (void (*)(void))PILHA, Reset_Handler, Parado, Parado, Parado, Parado, Parado, 0, 0, 0, 0, Parado, Parado, 0, Parado,
    SysTick_Handler,
};
