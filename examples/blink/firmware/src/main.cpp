#include <Arduino.h>

// O LED D1 do esquemático está ligado ao GPIO2 através de R1.
const int LED_PIN = 2;

void setup() {
  Serial.begin(115200);
  pinMode(LED_PIN, OUTPUT);
  Serial.println("blink: arranque");
}

void loop() {
  digitalWrite(LED_PIN, HIGH);
  Serial.println("LED ligado");
  delay(500);
  digitalWrite(LED_PIN, LOW);
  Serial.println("LED desligado");
  delay(500);
}
