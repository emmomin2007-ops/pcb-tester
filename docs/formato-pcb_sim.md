# Formato `.pcb_sim` (versão 1)

Um `.pcb_sim` é o projeto de simulação do pcbsim: diz que placa simular, com que
firmware, e o que está ligado aos conectores. É texto [TOML](https://toml.io), para
poder ser escrito pela IA, editado na janela do pcbsim ou à mão, e lido de volta
por qualquer um deles.

```sh
pcbsim criar pasta_do_projeto          # escreve <pasta>/<pasta>.pcb_sim com o que encontra
pcbsim validar projeto.pcb_sim         # mostra o ambiente que dá, sem simular
pcbsim simular projeto.pcb_sim         # abre a janela e corre
pcbsim simular pasta_do_projeto        # usa o .pcb_sim da pasta, se houver só um
```

Na janela, **Editar** (painel dos periféricos) abre o editor das entradas e saídas;
**Guardar e aplicar** escreve o ficheiro e muda a simulação sem reiniciar o
firmware. **Abrir…** (no topo) troca de projeto.

## Exemplo

```toml
formato = "pcb_sim"
versao = 1
nome = "reles-4-canais"
notas = "Texto livre (opcional)."

[placa]
esquematico = "reles-4-canais.kicad_sch"   # caminhos relativos a este ficheiro
pcb = "reles-4-canais.kicad_pcb"
ligacoes = "cobre"                         # "cobre" (como vai ser fabricada) ou "esquema"

[firmware]
pasta = "firmware"                         # pasta com o platformio.ini
env = "esp32dev"                           # opcional: ambiente do PlatformIO
flash = ""                                 # opcional: imagem de flash já pronta

[[externo]]
id = "USB1"
tipo = "fonte"
conector = "USB1.11"
nome = "USB-C"
ligado = true
origem = "auto"

[externo.parametros]
tensao_v = 5.0
corrente_max_a = 1.0

[[externo]]
id = "BOTAO1"
tipo = "botao"
conector = "J5.2"
nome = "Botão de reset externo"
ativo = "baixo"
ligado = true
origem = "manual"

[externo.parametros]
premido = false
```

## `[[externo]]`: o que está ligado aos conectores

Sem nenhum `[[externo]]`, o pcbsim usa o que encontra sozinho na placa. Com eles:

* cada entrada com o `id` de um periférico encontrado **altera-o**, e com
  `ligado = false` **retira-o** da simulação (fica no ficheiro para se poder repor);
* um `id` que o pcbsim não encontrou **acrescenta** um periférico no pino `conector`;
* periféricos encontrados que não estão no ficheiro (ex.: a placa mudou) entram no
  fim e aparecem marcados como novos;
* a **ordem** no ficheiro é a ordem no painel da janela.

| Campo | Para quê |
|---|---|
| `id` | Identificador único. Para os encontrados é a referência (`J1`, `USB1`, `J3.2`). |
| `tipo` | `fonte`, `bateria`, `carga` (num relé), `led`, `sinal` (saída), `botao`, `interruptor`, `entrada`, `analogico`, `ecra`, `sensor`. |
| `conector` | Onde liga: um pino (`J3.2`) ou, para a carga de um relé e para o ecrã/sensor I2C, o conector (`J1`). |
| `gpio` | Opcional. Sem ele, o GPIO vem das pistas da placa. Se for diferente do que as pistas dão, a simulação usa-o, mas fica um aviso. |
| `ativo` | Opcional: `alto` ou `baixo`. Sem ele, vem do circuito (botões e interruptores: `baixo`, isto é, ligam a GND). |
| `nome` | Texto que aparece na janela. |
| `ligado` | `false` retira-o da simulação. |
| `origem` | `auto` (encontrado pelo pcbsim) ou `manual` (acrescentado). Só informativo. |

`[externo.parametros]` conforme o tipo:

| Tipo | Parâmetros |
|---|---|
| `fonte`, `bateria` | `tensao_v`, `corrente_max_a`. A tensão entra no modelo elétrico (reguladores, relés, LEDs). |
| `bateria` | também `capacidade_mah` (1000), `carga_pct` (100, ao arrancar) e `resistencia_ohm` (0,15, resistência interna). A tensão segue a curva de uma célula de lítio, escalada pela `tensao_v` nominal. |
| `led` | `cor` (`vermelho`, `verde`, `azul`, `amarelo`, `laranja`, `branco`). |
| `carga` | `rele` (o relé que a comanda), `carga` (texto: o que está ligado). |
| `botao`, `interruptor` | `premido` (estado ao arrancar). |
| `entrada` | `nivel` (0 ou 1 ao arrancar). |
| `analogico` | `tensao_v` (tensão ao arrancar), `tensao_max_v` (máximo do cursor, 3,3 por omissão). |
| `ecra` | `endereco` (0x3C por omissão); `sda`/`scl` (pinos, se o nome do pino ou da net não disser SDA/SCL). |
| `sensor` | `endereco` (0x44), `temperatura_c`, `humidade` (%), `sda`/`scl`. |

As entradas chegam ao firmware (GPIO_IN, interrupções e ADC) com o QEMU do pcbsim
(`pcbsim instalar-qemu --compilar`). Um `analogico` tem de estar num GPIO com ADC
(32-39 no ADC1; 0, 2, 4, 12-15, 25-27 no ADC2, que não funciona com o Wi-Fi):
noutro pino, `pcbsim validar` dá erro.

O `ecra` é um OLED SSD1306 de 128x64 e o `sensor` um SHT3x (temperatura e
humidade), ambos no I2C. O pcbsim procura no conector os pinos SDA e SCL e segue as
pistas até ao ESP32: se algum não chegar a um GPIO, o módulo não responde no
firmware (como na placa real) e a validação dá erro. Avisa também se faltarem os
pull-ups na placa. Há um ecrã e um sensor no máximo por simulação.

```toml
[[externo]]
id = "OLED1"
tipo = "ecra"
conector = "J4"

[externo.parametros]
endereco = 0x3C
```

```toml
[[externo]]
id = "J3.1"
tipo = "analogico"
conector = "J3.1"
nome = "Potenciómetro (cursor)"

[externo.parametros]
tensao_v = 1.65
tensao_max_v = 3.3
```

## `[[peca]]`: fichas de peças que não estão na biblioteca

Mesmo formato das fichas da biblioteca (`src/pcbsim/biblioteca/LEIA-ME.md`). As
fichas do `.pcb_sim` ganham a todas as outras, por isso a IA só tem de escrever as
peças que o `pcbsim validar` diz que não reconhece.

```toml
[[peca]]
id = "rele-24v"
tipo = "rele"
reconhecer.valor = ["^G5LE-1-24"]
pinos = { bobina_a = ["1"], bobina_b = ["2"], com = ["COM"], no = ["NO"], nc = ["NC"] }
eletrico = { v_bobina_v = 24.0, r_bobina_ohm = 1440, operar = 0.75 }
```

## Regras

* Os caminhos são relativos à pasta do `.pcb_sim`; ao **Guardar como…** noutra
  pasta, são recalculados.
* A simulação usa sempre as ligações do cobre (`ligacoes = "cobre"`): o ficheiro diz
  o que está fora da placa, nunca muda as pistas.
* Campos desconhecidos são ignorados, para versões futuras poderem acrescentar coisas.
