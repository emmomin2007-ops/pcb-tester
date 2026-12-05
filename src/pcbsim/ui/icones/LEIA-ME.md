# Ícones do pcbsim

Os ícones da janela (cartões dos periféricos, separadores, ferramentas) são ficheiros SVG
nesta pasta, um por ícone. O servidor serve-os em `/icones/<nome>.svg`
(`estaticos.icones()`); o `_modelo.svg` não é servido. As regras são verificadas por
`tests/test_icones.py`.

## Regras

| | Regra |
|---|---|
| Grelha | `viewBox="0 0 24 24"`, sem `width`/`height` (o tamanho dá-o quem usa o ícone). |
| Área útil | 20 × 20 (margem de 2 em cada lado: coordenadas entre 2 e 22). Só um traço que precise de ar (ex.: o bico da bateria) pode chegar a 1–23. |
| Formas-guia | Círculo Ø20, quadrado 18 × 18, retângulo deitado 20 × 14 e em pé 14 × 20 (estão no `_modelo.svg`). Usa a que tiver o peso visual mais parecido com o objeto: assim os ícones parecem todos do mesmo tamanho. |
| Traço | `stroke-width="2"` em todos os ícones, nunca outro valor. Extremidades e cantos redondos (`stroke-linecap="round"`, `stroke-linejoin="round"`). |
| Cantos | Raio 2 nos retângulos grandes, 1–1,5 nos pequenos. Cantos de pista a 45° (como no cobre). |
| Preenchimento | Contorno por omissão (`fill="none"`). Só pontos e detalhes pequenos (ponto de um botão, carga da bateria, pads) levam `fill="currentColor" stroke="none"`, no máximo ¼ da área do ícone. |
| Cor | Só `currentColor`. A cor dá-a a categoria, fora do ficheiro (ver abaixo). Nada de cores fixas, gradientes, sombras, opacidade, `style` ou `transform`. |
| Coordenadas | Números inteiros ou meios (x,5). Traços horizontais e verticais em coordenadas inteiras. |
| Conteúdo | Sem texto, sem letras desenhadas a imitar texto (exceção: símbolos técnicos curtos como o "A" do ADC). Uma ideia por ícone; se precisar de legenda, a legenda vai no `title` do botão. |
| Elementos | `svg`, `g`, `path`, `circle`, `rect`, `line`, `polyline`, `ellipse`. Sem comentários no ficheiro final. |
| Tamanhos de uso | 20 px nos cartões e na barra, 16 px em listas e 24 px em botões grandes. Não usar abaixo de 16 px. |

## Cores por categoria

Os ícones dos periféricos têm a cor da categoria; os das ferramentas e dos separadores usam a
cor do texto à volta (herdam `color`). As variáveis estão na `barra.css` (por tema); o `app.js` tem uma
cor de recurso que serve nos dois temas.

| Categoria | Variável | Claro | Escuro | Tipos |
|---|---|---|---|---|
| Energia | `--icone-energia` | `#C98A12` | `#E6B04A` | fonte, bateria, pre_carga |
| Saídas e cargas | `--icone-saida` | `#2F7FD8` | `#5A9BE6` | carga, sinal, led, rele |
| Entradas | `--icone-entrada` | `#8A5CD6` | `#B592F2` | botao, interruptor, entrada, reset, analogico |
| Comunicação e sensores | `--icone-comunicacao` | `#139FC0` | `#34BED8` | ecra, sensor, can, adc_isolado |

O azul das saídas é a cor de destaque da janela (`--main-color-fixed`, `#2F7FD8`); o ciano da
comunicação é a cor de "info".

## Nomes dos ficheiros

- Periféricos: o id do tipo, como em `projeto_sim.TIPOS` (`pre_carga.svg`, `adc_isolado.svg`).
- Ferramentas e separadores: o nome da ação ou da ferramenta (`simular.svg`, `multimetro.svg`).
- Minúsculas, sem acentos, `_` entre palavras, `.svg`. Ficheiros que começam por `_` não são
  servidos (modelos e rascunhos).

## Acrescentar um ícone

1. Copia `_modelo.svg` para `<nome>.svg`.
2. Desenha dentro do grupo `desenho`, por cima das guias, com as regras acima.
3. Apaga o grupo `guias`, o grupo `desenho` (deixa só as formas) e os comentários.
4. Se for um tipo de periférico, acrescenta-o a `CATEGORIA_ICONE` no `app.js`; o cartão usa
   `icone("<nome>")`. Para usar fora dos cartões (separadores, ferramentas), põe o SVG em linha
   ou numa `<img src="/icones/<nome>.svg">` (numa `<img>` o `currentColor` fica preto: para ter
   cor, põe o SVG em linha).
5. Corre `pytest tests/test_icones.py`.

## Logótipo

- Ficheiro: `../logotipo.svg` (1024 × 1024, quadrado com cantos de raio 185 na área de 824 da
  grelha dos ícones do macOS). É a fonte única: o `empacotar/mac/icone.py` gera dele o `.icns`
  da app e do `.dmg`. Só pode ter `rect`, `circle`, `path` com M/H/V/L absolutos e um gradiente
  vertical de duas paragens (o `icone.py` recusa o resto).
- Desenho: uma pista em onda quadrada, com cantos a 45°, entre duas vias, sobre grafite
  (`#2E3539` → `#1A1E21`); pista e vias em `#2F7FD8`.
- Marca sem fundo, para a janela: `pcbsim.svg` (a mesma pista na grelha de 24, com `currentColor`).
- Não mudar as cores, rodar, esticar, juntar texto por cima ou pôr a marca sobre um fundo
  com pouco contraste.
