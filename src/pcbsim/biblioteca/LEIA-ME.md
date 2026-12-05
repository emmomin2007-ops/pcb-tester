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

Os valores vêm da datasheet, não de memória. A IA lê-a com as ferramentas MCP
`procurar_componente` e `ler_datasheet` (índice local em `~/.pcbsim/componentes`,
ver `src/pcbsim/componentes.py`).

Ordem de procura: biblioteca do projeto (`<projeto>/pcbsim-biblioteca/`), a do
utilizador (`~/.pcbsim/biblioteca/`) e esta. A IA só tem de escrever uma ficha
quando uma peça não é reconhecida; fica guardada para a próxima vez.

Tipos: resistencia, condensador, bobine, fusivel, led, diodo, npn, pnp, nmos, pmos,
opto, rele, regulador, mcu, conector, botao, interruptor, protecao, ci, buffer, cristal, mecanico.
