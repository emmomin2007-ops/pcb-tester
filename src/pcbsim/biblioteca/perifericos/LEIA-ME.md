# Catálogo de periféricos externos

Cada ficheiro `.toml` tem uma ou mais `[[periferico]]`. Uma ficha é uma
**predefinição** de um tipo de periférico que o pcbsim já sabe simular (o "motor"):
dá-lhe um nome, uma categoria e valores para os parâmetros. Um tipo novo (ex.: um
termístor NTC) continua a precisar de código; uma ficha só junta valores.

```toml
[[periferico]]
id = "fonte-bancada-24v"        # letras minúsculas, algarismos e hífenes
motor = "fonte"                 # um dos tipos do .pcb_sim (ver abaixo)
nome = "Fonte de bancada 24 V / 3 A"
categoria = "alimentacao"
descricao = "Fonte de laboratório regulada a 24 V, com o limite nos 3 A."
datasheet = ""                  # opcional: ligação para a datasheet
parametros = { tensao_v = 24.0, corrente_max_a = 3.0 }
```

## Usar uma ficha no `.pcb_sim`

```toml
[[externo]]
id = "ALIM"
tipo = "fonte"
conector = "J1.1"
predefinicao = "fonte-bancada-24v"
parametros = { tensao_v = 23.5 }   # opcional: sobrepõe-se ao da ficha
```

O tipo e os parâmetros vêm da ficha; os `parametros` do `[[externo]]` ganham aos
dela. Ao guardar, o pcbsim só escreve o que é diferente da ficha (o `nome` e os
parâmetros iguais não se repetem): mudar uma ficha muda todos os projetos que a usam
e não a alteraram. Se a ficha desaparecer, o periférico fica com o `tipo` e os
valores por omissão desse tipo, e a verificação da placa mostra um erro.

Na janela: **Editar** → **+ Do catálogo**. Na linha de comandos:
`pcbsim perifericos [pasta do projeto]`. Para a IA: ferramenta MCP
`listar_perifericos`.

## Onde estão as fichas

Por ordem de prioridade (com o mesmo `id`, a primeira ganha):

1. do projeto: `<pasta do .pcb_sim>/pcbsim-biblioteca/perifericos/*.toml`;
2. do utilizador: `~/.pcbsim/biblioteca/perifericos/*.toml`;
3. as que vêm com o pcbsim (esta pasta).

## Motores, categorias e parâmetros

Categorias: `alimentacao`, `entradas`, `saidas`, `i2c`, `can`, `tracao`, `outros`.

| Motor | Parâmetros |
|---|---|
| `fonte` | `tensao_v`, `corrente_max_a` |
| `bateria` | `tensao_v` (nominal: 3,7 V por célula), `corrente_max_a`, `capacidade_mah`, `carga_pct`, `resistencia_ohm` |
| `carga` | `rele`, `carga` (texto) |
| `led` | `cor` (vermelho, verde, azul, amarelo, laranja, branco) |
| `sinal` | — |
| `botao`, `interruptor` | `premido` (true/false) |
| `entrada` | `nivel` (0 ou 1) |
| `analogico` | `tensao_v`, `tensao_max_v` |
| `ecra` | `endereco`, `sda`, `scl` |
| `sensor` | `endereco`, `sda`, `scl`, `temperatura_c`, `humidade` |
| `can` | `periodicos` (ex.: `["100#01@50"]`), `descodificar` |
| `pre_carga` | os do sistema de tração (ver `docs/formato-pcb_sim.md`) |

Os parâmetros estão no SI (V, A, Ω, °C) e são os mesmos do `[[externo]]` (ver
`docs/formato-pcb_sim.md`). Uma ficha com um parâmetro que o motor não usa é
recusada, com o erro na verificação da placa.

## Que fichas entram aqui

Só periféricos genéricos, com valores que se podem confirmar (norma, datasheet).
As fichas de uma placa ou de um carro concreto (ex.: bateria LV, mensagens CAN e
sistema de tração do EV02) ficam na pasta do projeto ou na do utilizador.
