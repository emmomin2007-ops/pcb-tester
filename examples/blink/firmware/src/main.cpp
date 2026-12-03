#include <Arduino.h>

// D1 (LED da placa) está no GPIO2 através de R1.
// O GPIO4 vai ao conector J1, onde se liga um LED externo.
const int LED_PLACA = 2;
const int LED_EXTERNO = 4;

void setup() {
  Serial.begin(115200);
  pinMode(LED_PLACA, OUTPUT);
  pinMode(LED_EXTERNO, OUTPUT);
  Serial.println("blink: arranque");
}

void loop() {
  digitalWrite(LED_PLACA, HIGH);
  digitalWrite(LED_EXTERNO, LOW);
  Serial.println("LED da placa ligado, LED externo desligado");
  delay(500);
  digitalWrite(LED_PLACA, LOW);
  digitalWrite(LED_EXTERNO, HIGH);
  Serial.println("LED da placa desligado, LED externo ligado");
  delay(500);
}
