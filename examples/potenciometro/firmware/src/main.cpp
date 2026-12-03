#include <Arduino.h>

// O potenciómetro (ou um sensor) liga ao J3: o cursor vai ao GPIO34 (ADC1, canal 6).
// O LED D1 da placa (GPIO2) pisca mais depressa quanto maior for a tensão.
const int LED_PLACA = 2;
const int POT = 34;

int ultimo = -1000;

void setup() {
  Serial.begin(115200);
  pinMode(LED_PLACA, OUTPUT);
  analogReadResolution(12);
  analogSetPinAttenuation(POT, ADC_11db);  // 0 a ~3,9 V de fundo de escala
  Serial.println("potenciometro: arranque");
}

void loop() {
  int bruto = analogRead(POT);  // 0..4095
  if (abs(bruto - ultimo) > 40) {
    ultimo = bruto;
    // Conta simples (sem calibração): 11 dB dá ~3900 mV no fundo de escala.
    Serial.printf("pot: %d (%d mV)\n", bruto, bruto * 3900 / 4095);
  }
  int meio_periodo = 50 + (4095 - bruto) / 8;  // ~560 ms a 0 V, 50 ms no máximo
  digitalWrite(LED_PLACA, HIGH);
  delay(meio_periodo);
  digitalWrite(LED_PLACA, LOW);
  delay(meio_periodo);
}
