# App: projetos e janela Início

A app deixa de abrir só um ficheiro de cada vez: tem uma janela **Início** com a
lista dos projetos, importa projetos do KiCad e ficheiros `.pcb_sim`, e passa daí à
simulação de sempre. Continua a ser uma janela nativa (pywebview), nunca o browser.

```sh
pcbsim inicio                                   # janela Início
pcbsim projetos                                 # lista no terminal
pcbsim projetos --importar-kicad PASTA [--firmware PASTA_FW] [--nome NOME]
pcbsim projetos --importar FICHEIRO.pcb_sim
pcbsim projetos --remover ID                    # só tira da lista
```

O PCBSim.app aberto sem ficheiro mostra o Início (antes perguntava qual abrir).
Uma pasta do KiCad arrastada para o ícone é importada para o espaço de trabalho
antes de compilar. Na janela da simulação, **‹ Início** volta à lista.

## Onde ficam as coisas

| O quê | Onde |
|---|---|
| Índice dos projetos e preferências (tema) | `~/.pcbsim/espaco.json` |
| Miniaturas das placas (cache) | `~/.pcbsim/miniaturas/` |
| Projeto importado do KiCad | `~/Documents/pcbsim-placas/<id>/<id>.pcb_sim` |
| Builds desse projeto | `~/Documents/pcbsim-placas/<id>/.pcbsim/` |
| `.pcb_sim` acrescentado com "Abrir ficheiro" | onde já estava (não é copiado) |

Importar do KiCad **nunca escreve na pasta do KiCad nem na do firmware**: o
`.pcb_sim` aponta para lá com caminhos relativos e os builds ficam ao lado dele.
O firmware pode estar fora da pasta do KiCad (caso da ELP: `…/Projetos_Placas/ELP_Precharge`
e `…/Firmware`). Tirar um projeto da lista não apaga ficheiros.

`PCBSIM_CASA` e `PCBSIM_ESPACO` mudam estas duas pastas (os testes usam-nas).

## Formato do índice (`espaco.json`, versão 1)

```json
{
  "formato": "pcbsim-espaco", "versao": 1,
  "preferencias": { "tema": "escuro" },
  "projetos": [
    {
      "id": "elp-precharge", "nome": "ELP Precharge",
      "criado": "2026-12-03T19:50:00", "aberto": "2026-12-03T20:10:00",
      "origem": { "tipo": "kicad", "pasta": "…/ELP_Precharge", "firmware": "…/Firmware" },
      "placas": [
        { "id": "principal", "nome": "ELP Precharge", "pcb_sim": "/Users/…/elp-precharge.pcb_sim",
          "resumo": { "mcu": "ESP32-S3-WROOM-1", "componentes": 120, "erros": 0, "avisos": 3, "firmware": true } }
      ]
    }
  ]
}
```

**Multi-placa.** Um projeto já tem uma lista de `placas`; hoje tem sempre uma. Para
projetos com várias placas falta (fase seguinte): acrescentar placas a um projeto,
as ligações entre elas (cabos entre conectores de placas diferentes, num ficheiro
do projeto ao lado dos `.pcb_sim`) e correr vários QEMU numa só simulação. Nada
disto obriga a mudar o índice nem o `.pcb_sim`.

## Interface

A interface usa o código do **OrcaSlicer** (a pedido do Rafael), em `src/pcbsim/ui/orca/`:

- **Início**: é a página inicial do OrcaSlicer (`resources/web/homepage`: HTML, `home.css`,
  `home.js`, `global.css`, `i18n.js`, jQuery e os ícones de "Novo projeto" e "Abrir
  projeto"). No OrcaSlicer essa página fala com o C++ por `SendWXMessage()`; aqui
  `ui/ponte.js` recebe as mesmas mensagens e manda-as ao servidor do Início
  (`inicio.py`) e aos diálogos da janela (pywebview). Os textos em português estão
  em `ponte.js` (`ORCA_UI_STRINGS`, que o `i18n.js` do OrcaSlicer usa).
- **Barra de separadores** (Início / Simular) e **cores das janelas**: `ui/barra.css`,
  com os valores do C++ do OrcaSlicer (barra `#3B4446`, separador escolhido `#009688`,
  fundo da vista 3D `#E7E7E7` / `#54545A`, títulos do painel lateral).
- **Janela da simulação**: painel lateral à esquerda como no OrcaSlicer, com as barras
  de título dele, os botões do `global.css` e os botões de vista (3D / Topo / Baixo) por
  cima da vista 3D, como a barra de ferramentas do OrcaSlicer.
- **Tema escuro e claro** nas duas janelas: o botão na barra muda-o e fica guardado em
  `espaco.json` (`preferencias.tema`); o servidor põe o tema no `<html>` antes de a
  página aparecer.
- As partes do OrcaSlicer que são C++/wxWidgets (vista 3D, painel de parâmetros) não
  se podem usar numa janela web: copiaram-se as cores e as medidas, não o código.

**Licença.** O OrcaSlicer é **AGPL-3.0**. A lista do que foi copiado ou adaptado, com o
commit de origem, está em `src/pcbsim/ui/orca/ORIGEM.md` (com o `LICENSE`). Para uso
interno nada muda; se a app for dada a outra pessoa, tem de ir com o código do pcbsim
sob a AGPL-3.0. Não se usou o logótipo nem imagens da marca OrcaSlicer.

## Próximas fatias (proposta)

1. **Separadores Preparar / Simular na mesma janela.** Hoje o Início e a simulação
   são processos seguidos (execv). Juntar numa só janela: *Preparar* mostra a placa
   em 3D, a verificação do cobre e o editor dos periféricos sem arrancar o QEMU;
   *Simular* corre o firmware.
2. **Painel lateral em árvore** (como a lista de objetos de um slicer): placas do
   projeto, componentes por tipo, periféricos externos; seleção ligada à vista 3D.
3. **Multi-placa** (ver acima).
4. **Bibliotecas** (separador próprio):
   - *Peças*: navegar/procurar as fichas TOML (`biblioteca/` + as do utilizador).
   - *Modelos 3D*: feitos os do KiCad (projeto, instalação, cache, biblioteca
     oficial) e a biblioteca de modelos associados à mão (`modelos3d.toml` do
     utilizador e do projeto, **Importar STEP…** na lista das peças sem modelo,
     `pcbsim modelos3d`, MCP `modelos3d_em_falta`/`associar_modelo3d`; ver
     `docs/modelos3d.md`). Por decidir: modelos da LCSC/EasyEDA (`easyeda2kicad`),
     se a licença deles o permitir.
   - *Datasheets e dados*: feito o índice local (`~/.pcbsim/componentes/`, `pcbsim
     componentes`, MCP `procurar_componente` e `ler_datasheet`). Falta mostrá-lo na
     janela. Consulta ao vivo por API (DigiKey) precisa de conta e chave: decisão do
     Rafael antes de implementar; nada de Octopart/Mouser guardado (os termos proíbem).
   - *Periféricos*: feito o catálogo de fichas `[[periferico]]`
     (`biblioteca/perifericos/`, `predefinicao` no `[[externo]]`, **+ Do catálogo**
     no editor, `pcbsim perifericos`, MCP `listar_perifericos`). Falta o separador
     para navegar no catálogo.
5. **Instrumentos e térmico (mais tarde, a pedido)**: osciloscópio, multímetro e
   câmara térmica como painéis de instrumentos; modelos térmicos por componente.
   A interface fica aberta para isso (painéis independentes ao lado da vista 3D).
   No modelo, `eletrico.Resultado` hoje guarda as tensões dos rails, o estado de
   cada periférico e os consumos por rail; para os instrumentos falta guardar a
   tensão de cada nó e a potência de cada componente, que o Newton-Raphson já
   calcula por dentro.
