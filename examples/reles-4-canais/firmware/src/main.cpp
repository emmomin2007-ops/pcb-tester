#include <Arduino.h>

// Placa de 4 relés (leomanangka/esp32-4-channel-relays).
// Cada canal é ativo a nível baixo: o GPIO puxa o LED do optoacoplador
// (e o LED indicador) para a massa, o transístor liga e o relé fecha.
const int CANAIS[4] = {21, 19, 18, 5};  // K1, K2, K3, K4

// SW2 liga o IO0 à massa (na PCB). Carregar dispara uma interrupção (flanco
// descendente); enquanto está premido, a sequência para e os relés ficam desligados.
const int BOTAO = 0;

volatile uint32_t toques = 0;  // contado na interrupção

void IRAM_ATTR ao_premir() {
  toques++;
}

void escrever(int canal, bool ligado) {
  digitalWrite(CANAIS[canal], ligado ? LOW : HIGH);
}

bool premido() {
  return digitalRead(BOTAO) == LOW;
}

// Espera `ms`, mas atende o botão entretanto.
void esperar(int ms) {
  static uint32_t vistos = 0;
  for (int t = 0; t < ms; t += 10) {
    if (toques != vistos) {
      vistos = toques;
      Serial.printf("interrupcao IO0: botao premido (%u)\n", (unsigned)vistos);
      for (int i = 0; i < 4; i++) escrever(i, false);
      while (premido()) delay(10);
      Serial.println("botao IO0 solto");
    }
    delay(10);
  }
}

void setup() {
  Serial.begin(115200);
  pinMode(BOTAO, INPUT_PULLUP);
  attachInterrupt(digitalPinToInterrupt(BOTAO), ao_premir, FALLING);
  for (int i = 0; i < 4; i++) {
    // Pôr o nível alto antes de passar a saída evita um impulso nos relés no arranque.
    digitalWrite(CANAIS[i], HIGH);
    pinMode(CANAIS[i], OUTPUT);
  }
  Serial.println("reles: arranque");
}

void loop() {
  for (int i = 0; i < 4; i++) {
    escrever(i, true);
    Serial.printf("rele %d ligado\n", i + 1);
    esperar(400);
    escrever(i, false);
    Serial.printf("rele %d desligado\n", i + 1);
  }
  esperar(400);
}
