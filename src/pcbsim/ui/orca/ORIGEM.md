# Origem: OrcaSlicer

Código e imagens tirados do [OrcaSlicer](https://github.com/SoftFever/OrcaSlicer),
commit `77e5424215e16acd2ddee605e65001cd0a8078bf` (3 dez 2026), a pedido do Rafael,
para a app do pcbsim ficar com o aspeto do OrcaSlicer.

**Licença: GNU AGPL-3.0** (texto completo em [LICENSE](LICENSE)). O jQuery é MIT
(o aviso de copyright está no início do ficheiro).

## Ficheiros

| Ficheiro aqui | Original no OrcaSlicer | Alterado? |
|---|---|---|
| `global.css` | `resources/web/include/global.css` | Sim: acrescentados os temas forçados pelo atributo `data-tema` (escuro/claro escolhido na app) |
| `home.css` | `resources/web/homepage/css/home.css` | Não |
| `home.js` | `resources/web/homepage/js/home.js` | Sim: sem contas, nuvem, modelos em destaque e plug-ins; cartões com miniatura da placa e etiquetas, textos escapados, menu de contexto, confirmação antes de limpar a lista |
| `i18n.js` | `resources/web/include/i18n.js` | Não (os textos em português estão em `../ponte.js`) |
| `jquery-3.6.0.min.js` | `resources/web/include/jquery-3.6.0.min.js` | Não (jQuery, licença MIT) |
| `img/i4.png`, `img/i5.png` | `resources/web/homepage/img/` | Não |
| `icones/tab_home_active.svg`, `tab_3d_active.svg`, `tab_preview_active.svg` | `resources/images/` | Não |

Derivados, fora desta pasta (também cobertos pela AGPL-3.0):

- `../inicio.html`: estrutura de `resources/web/homepage/index.html` (painel da esquerda,
  `MenuArea`, `RecentFileArea`, `FileList`), sem as contas e a nuvem.
- `../barra.css`: valores tirados do C++ do OrcaSlicer: barra de separadores
  (`src/slic3r/GUI/Notebook.cpp`: fundo `#3B4446`, botões 132×36 e 40×36, escolhido
  `#009688`), versões escuras (`src/slic3r/GUI/Widgets/StateColor.cpp`), fundo da vista 3D
  (`src/slic3r/GUI/GLCanvas3D.cpp`: `#E7E7E7` / `#54545A`) e barra de ferramentas
  (`src/slic3r/GUI/ImGuiWrapper.cpp`: `#FAFAFA` / `#393C42`).
- `../app.html`: as cores e os botões passaram a ser os do `global.css` e da `barra.css`.

Não foram usados o logótipo nem outras imagens da marca OrcaSlicer (a miniatura em
falta é `../sem-placa.svg`, do pcbsim).

## O que isto implica

A interface faz parte do mesmo programa, por isso o pcbsim inteiro é distribuído sob a
AGPL-3.0-or-later (`LICENSE` na raiz do repositório). Quem distribuir a app (ou o `.dmg`)
tem de dar também o código-fonte do pcbsim.

## Atualizar ou tirar

- Atualizar: copiar de novo os ficheiros "Não" alterados e voltar a aplicar as alterações
  descritas acima (procurar "pcbsim" nos comentários).
- Tirar: apagar esta pasta, `../ponte.js`, `../inicio.css` e `../barra.css`, e voltar a
  fazer a página Início e as cores da janela sem eles.
