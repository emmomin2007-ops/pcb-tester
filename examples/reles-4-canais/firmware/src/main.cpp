#include <Arduino.h>

// Placa de 4 relés (leomanangka/esp32-4-channel-relays).
// Cada canal é ativo a nível baixo: o GPIO puxa o LED do optoacoplador
// (e o LED indicador) para a massa, o transístor liga e o relé fecha.
const int CANAIS[4] = {21, 19, 18, 5};  // K1, K2, K3, K4

void escrever(int canal, bool ligado) {
  digitalWrite(CANAIS[canal], ligado ? LOW : HIGH);
}

void setup() {
  Serial.begin(115200);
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
    delay(400);
    escrever(i, false);
    Serial.printf("rele %d desligado\n", i + 1);
  }
  delay(400);
}
