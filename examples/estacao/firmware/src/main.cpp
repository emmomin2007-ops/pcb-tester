#include <Arduino.h>
#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include <Adafruit_SHT31.h>

// Estação: o ecrã OLED (0x3C) e o sensor SHT31 (0x44) ligam ao conector I2C J4
// (SDA no GPIO21, SCL no GPIO22). O potenciómetro no J3 (GPIO34) escolhe o
// limite de temperatura: acima dele, o LED D1 (GPIO2) acende.
const int LED_PLACA = 2;
const int POT = 34;

Adafruit_SSD1306 ecra(128, 64, &Wire, -1);
Adafruit_SHT31 sensor;
bool tem_ecra = false, tem_sensor = false;

void setup() {
  Serial.begin(115200);
  pinMode(LED_PLACA, OUTPUT);
  Wire.begin(21, 22);
  tem_ecra = ecra.begin(SSD1306_SWITCHCAPVCC, 0x3C);
  tem_sensor = sensor.begin(0x44);
  Serial.printf("estacao: arranque (ecra %s, sensor %s)\n", tem_ecra ? "ok" : "NAO ENCONTRADO",
                tem_sensor ? "ok" : "NAO ENCONTRADO");
}

void loop() {
  float t = tem_sensor ? sensor.readTemperature() : NAN;
  float h = tem_sensor ? sensor.readHumidity() : NAN;
  // 0..3,3 V no potenciómetro -> limite de 10 a 40 °C (1,65 V dá 25 °C).
  // Com 11 dB, 4095 corresponde a ~3,9 V (conta sem calibração).
  float volts = analogRead(POT) * 3.9f / 4095.0f;
  float limite = 10.0f + 30.0f * volts / 3.3f;
  bool quente = !isnan(t) && t > limite;
  digitalWrite(LED_PLACA, quente ? HIGH : LOW);
  Serial.printf("T=%.1f C  H=%.1f %%  limite=%.1f C  %s\n", t, h, limite, quente ? "QUENTE" : "ok");

  if (tem_ecra) {
    ecra.clearDisplay();
    ecra.setTextColor(SSD1306_WHITE);
    ecra.setTextSize(1);
    ecra.setCursor(0, 0);
    ecra.print("Estacao pcbsim");
    ecra.setTextSize(2);
    ecra.setCursor(0, 16);
    ecra.printf("%.1f C", t);
    ecra.setCursor(0, 36);
    ecra.printf("%.0f %%", h);
    ecra.setTextSize(1);
    ecra.setCursor(0, 56);
    ecra.printf("limite %.0f C %s", limite, quente ? "!" : "");
    ecra.display();
  }
  delay(500);
}
