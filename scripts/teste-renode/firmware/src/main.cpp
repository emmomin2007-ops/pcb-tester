// Pisca o LED do PD12 a cada 250 ms e escreve na série: dá para medir no Renode
// o período em tempo virtual (500 ms) e ver a UART.
#include <Arduino.h>

static uint32_t n = 0;

void setup() {
  pinMode(PD12, OUTPUT);
  Serial.begin(115200);
  Serial.println("pcbsim: blink no Renode");
}

void loop() {
  digitalWrite(PD12, (n & 1) ? HIGH : LOW);
  Serial.print("blink ");
  Serial.println(n);
  n++;
  delay(250);
}
