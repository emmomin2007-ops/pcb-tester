# Origem desta placa

- Projeto: ESP32 4 Channel Relays, de Leo Manangka
- Repositório: https://github.com/leomanangka/esp32-4-channel-relays (commit 3c7d3b1)
- Licença: CERN-OHL-P-2.0 (ver `LICENSE`)
- Ficheiros copiados sem alterações, só renomeados: `reles-4-canais.kicad_sch` e `reles-4-canais.kicad_pcb`.
- O firmware em `firmware/` foi escrito para o pcbsim (não faz parte do projeto original).

O que o pcbsim reconhece nesta placa:

- MCU: ESP32-WROOM-32 (U4)
- LEDs D2, D4, D6, D8 nos GPIO 21, 19, 18 e 5, ativos a nível baixo, em série com o LED de um PC817 e uma resistência de 1 kΩ
- Relés K1 a K4, comandados pelos mesmos GPIO através do PC817 e de um BC547
- Terminais J1 a J4 (NO, COM, NC) ligados aos contactos dos relés: aparecem no painel como cargas externas
- USB-C (USB1): fonte de 5 V
- D1: LED de alimentação, sempre aceso

Os modelos 3D próprios do projeto (`lib/3dmodel/`: relé, USB-C e botão) vêm do
mesmo repositório e têm a mesma licença. Os restantes modelos são os da
biblioteca oficial do KiCad (`${KICAD6_3DMODEL_DIR}`).
