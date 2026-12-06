# Biblioteca de peças do pcbsim

Cada ficheiro `.toml` tem uma ou mais `[[peca]]`. Uma peça diz:

- `id`, `tipo` e `descricao`;
- `reconhecer`: como a encontrar num esquemático. Listas de expressões regulares
  para `valor` (valor e campos como MPN), `lib` (símbolo), `footprint` e `ref`
  (prefixo da referência). Basta um de `valor`/`lib`/`footprint` bater; se houver
  `ref`, também tem de bater. `prioridade` desempata (peças concretas > genéricas);
- `pinos`: o papel de cada pino, por nome ou número (o primeiro que existir ganha).
  Peças com várias unidades (ex.: dois transístores num chip) usam `unidades`;
- `eletrico`: os valores usados na simulação elétrica (SI: V, A, Ω), com os mínimos
  da datasheet para a verificação de pior caso;
- `datasheet` (opcional): o endereço da datasheet de onde vêm os valores. Num
  comentário ao lado de cada valor, a página ou a tabela (ex.: `# p. 5, tabela 7.5`).

### Máximos absolutos (sobretensões)

Com estes campos no `eletrico`, uma tensão acima do máximo é um **erro** ("Sobretensão:
... na placa real fica destruído"), verificado com as tensões dos rails sem carga
(`eletrico.sobretensoes`). Sem o campo, a peça não é verificada: o valor vem da
tabela "Absolute Maximum Ratings" da datasheet, nunca de um palpite.

| Tipo | Campo | O que se compara |
|---|---|---|
| `mcu` | `v_max_alim_v` | a net do pino `alimentacao` |
| `mcu` | `v_max_pino_v` | cada GPIO ligado diretamente a um rail |
| `regulador` | `v_max_entrada_v` | a net do pino `entrada` |
| `rele` | `v_max_bobina` (fração de `v_bobina_v`, ex.: 1.3) | a bobina, com o lado que não está num rail à massa |

Quando a ficha junta peças de fabricantes diferentes, o máximo pode ir por peça, numa
tabela {expressão regular do valor/MPN = número}; a peça sem número na tabela não é
verificada:

```toml
eletrico = { vout_v = 3.3, v_max_entrada_v = { "AMS1117" = 15.0, "LM1117" = 20.0 } }
```

Uma fonte externa com tensão negativa numa net que não é negativa pelo nome (`-12V`,
`VEE`, `NEG`) também é um erro: polaridade invertida.

Os valores vêm da datasheet, não de memória. A IA lê-a com as ferramentas MCP
`procurar_componente` e `ler_datasheet` (índice local em `~/.pcbsim/componentes`,
ver `src/pcbsim/componentes.py`).

Ordem de procura: as fichas `[[peca]]` do próprio `.pcb_sim`, a biblioteca do projeto
(`pcbsim-biblioteca/` ao lado do `.pcb_sim` e ao lado do esquemático), a do
utilizador (`~/.pcbsim/biblioteca/`) e esta. A IA só tem de escrever uma ficha
quando uma peça não é reconhecida; com a ferramenta MCP `guardar_ficha` fica na
biblioteca do utilizador (um ficheiro `<id>.toml`) e serve para a próxima vez.

Tipos: resistencia, condensador, bobine, fusivel, led, diodo, npn, pnp, nmos, pmos,
opto, rele, regulador, mcu, conector, botao, interruptor, protecao, ci, buffer, cristal, mecanico.

## Modelo SPICE do fabricante (`[peca.spice]`, opcional)

Para o ngspice (`pcbsim spice`, MCP `netlist_spice`, osciloscópio analógico) a peça
entra com o modelo do fabricante quando a ficha o tem:

```toml
[peca.spice]
ficheiro = "modelos/BC817.lib"   # relativo ao .toml da ficha (o .lib/.mod do fabricante)
modelo = "BC817"                 # nome do .model ou do .subckt
elemento = "Q"                   # Q, D, M, X (subcircuito, por omissão)...
pinos = ["c", "b", "e"]          # papéis da ficha (pinos/unidades), pela ordem do modelo
```

Sem `[peca.spice]`, o pcbsim usa os campos `Sim.*` do esquemático do KiCad (se os
houver) ou um modelo feito com os números do `eletrico` (Vf, hFE, Vgs(th), Rds(on),
CTR, bobina e contactos do relé). Os ficheiros dos fabricantes guardam-se com as
fichas do projeto ou do utilizador; confirma a licença antes de os pôr no pcbsim.

Peças sem modelo nenhum (tipos `ci`, `protecao`, `cristal`, `jumper`...) ficam fora do
ngspice, e as nets que só ligam a elas ficam sem sinal no osciloscópio analógico. O MCP
`modelos_spice_em_falta` lista-as; a IA lê a datasheet e escreve uma ficha só para essa
peça (id próprio, `reconhecer` pelo MPN, prioridade maior que a da ficha do pcbsim) com
`[peca.spice]` e `ficheiro = "modelos/<id>.lib"`, e passa o texto do modelo (do
fabricante ou comportamental, com a página de cada valor) em `guardar_ficha` com
`modelo_spice`. O pcbsim confere o `.subckt`/`.model`, as portas contra os `pinos` e
corre-o no ngspice (`netlist_spice.validar_modelo`) antes de o guardar ao lado da ficha.
