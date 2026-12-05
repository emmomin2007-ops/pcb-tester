"""Leitura dos GPIOs no código do firmware (para a IA acertar o .pcb_sim)."""

from pathlib import Path

from pcbsim import pinos_firmware

EX = Path(__file__).resolve().parent.parent / "examples"


def test_exemplos_arduino():
    r = pinos_firmware.analisar(EX / "estacao" / "firmware")
    assert r.direcao(2) == "saida" and r.direcao(34) == "analogico"
    assert {u.papel for u in r.usos if u.gpio in (21, 22)} == {"i2c_sda", "i2c_scl"}
    r = pinos_firmware.analisar(EX / "reles-4-canais" / "firmware")
    assert r.direcao(0) == "entrada"
    assert all(r.direcao(g) == "saida" for g in (21, 19, 18, 5))  # tabela CANAIS[]
    assert not r.nao_resolvidos


def test_esp_idf(tmp_path):
    (tmp_path / "main").mkdir()
    (tmp_path / "main" / "pinos.h").write_text(
        "#pragma once\n#define PIN_AIR_P GPIO_NUM_16\n#define PIN_SDC  (gpio_num_t)8  // SDC\n"
        "static const gpio_num_t PIN_AUX = GPIO_NUM_17;\nconstexpr int CAN_TX = 4, CAN_RX = 5;\n"
    )
    (tmp_path / "main" / "main.c").write_text(
        '#include "pinos.h"\n'
        "void app_main(void) {\n"
        "  gpio_config_t s = {\n    .pin_bit_mask = (1ULL << PIN_AIR_P) | BIT64(15),\n    .mode = GPIO_MODE_OUTPUT,\n  };\n"
        "  gpio_config(&s);\n"
        "  gpio_config_t e = { .mode = GPIO_MODE_INPUT, .pin_bit_mask = 1ULL << PIN_AUX };\n"
        "  gpio_set_level(PIN_AIR_P, 1);\n"
        "  twai_general_config_t g = TWAI_GENERAL_CONFIG_DEFAULT(CAN_TX, CAN_RX, TWAI_MODE_NORMAL);\n"
        "  adc_oneshot_config_channel(adc, ADC_CHANNEL_7, &cfg);  /* gpio_set_level(3, 1) */\n"
        "  gpio_set_level(pinos[i], 0);\n"
        "}\n"
    )
    r = pinos_firmware.analisar(tmp_path, familia="esp32s3")
    assert r.direcao(16) == "saida" and r.direcao(15) == "saida"
    assert r.direcao(17) == "entrada"
    assert r.direcao(4) == "barramento" and {u.papel for u in r.usos if u.gpio == 5} == {"can_rx"}
    assert r.direcao(8) == "analogico"  # ADC1_CH7 = GPIO8 no S3
    assert r.direcao(3) is None  # estava num comentário
    assert any("pinos[i]" in e for e, _, _ in r.nao_resolvidos)
    assert "GPIO16 [saida]" in r.texto()
