# pcbsim no Windows

O pcbsim corre no Windows 10 e 11 (x64) com o mesmo código, as mesmas funções e os
mesmos resultados do macOS. Este documento diz o que muda no Windows, como se instala
para desenvolver e como é verificado. A aplicação com instalador (o equivalente ao
`PCBSim.app`) está em [app-windows.md](app-windows.md).

## O que muda (e só no Windows)

O que é diferente de um sistema para outro está num só módulo,
`src/pcbsim/plataforma.py`. O resto do pcbsim não dá pela diferença.

| No macOS e no Linux | No Windows | Onde |
|---|---|---|
| Sockets unix entre o pcbsim e o QEMU (série, USB, QMP) | TCP em 127.0.0.1: o pcbsim escuta numa porta livre e o QEMU liga-se, sem esperas no envio | `plataforma.Ponto` |
| O rasto das escritas nos registos vem pelo stderr do QEMU | Vem por um pipe com nome (`-D`): no Windows o stderr é escrito carácter a carácter e a simulação ficava várias vezes mais lenta | `plataforma.Registo` |
| Um vigia em `sh` mata o QEMU se o pcbsim morrer | Um job object do Windows faz o mesmo (também ao Renode) | `plataforma.vigiar` |
| A série de um STM32 no Renode lê-se de um ficheiro | Vem por um terminal de rede do Renode, em 127.0.0.1 (no Windows o Renode não deixa ler o ficheiro enquanto corre) | `renode.py` |
| Programas de linha de comandos lançados pela app | Arrancam sem janela de consola (senão cada um abria uma janela preta) | `plataforma.sem_janelas_de_consola` |
| Os ficheiros vão para o QEMU e para o Renode pelo caminho deles | Um caminho com letras fora do ASCII (a pasta de um utilizador chamado José) vai por outro caminho para o mesmo ficheiro, só com ASCII: o nome curto do Windows ou uma junção em `%ProgramData%\pcbsim\atalhos`. O QEMU para Windows não abre os outros | `plataforma.caminho_ascii` |
| Janela: pywebview sobre o WebKit | pywebview sobre o WebView2 (o motor do Edge) | `janela.py` |
| A vista 3D não tira o processador à simulação | O WebView2 põe o processo que desenha a janela à frente dos outros programas. Sem placa gráfica (máquina virtual, ambiente de trabalho remoto) é o processador que desenha a vista 3D, com os núcleos todos, e o QEMU ficava à espera. Um vigia mede esse processo; se ocupar mais de um núcleo, troca as prioridades: o desenho passa à normal, o pcbsim e o QEMU para acima do normal. Com placa gráfica nada muda | `plataforma.vigiar_o_desenho` |
| `PCBSim.app` (`app_mac.py`) | `app_win.py`: o ficheiro do Explorador, uma só janela, registo, caixas de mensagem | `app_win.py` |
| Projetos em `~/Documents/pcbsim-placas` | Na pasta Documentos que o Windows indicar (pode estar no OneDrive ou noutro disco) | `plataforma.documentos` |
| Registo em `~/Library/Logs/pcbsim/pcbsim.log` | `%LOCALAPPDATA%\pcbsim\Logs\pcbsim.log` | `app_win.py` |
| "Mostrar no Finder" | "Mostrar no Explorador" | `plataforma.mostrar_no_gestor`, `ui/ponte.js` |
| Saída de texto em UTF-8 | UTF-8 também quando vai para um ficheiro ou para outro programa (o servidor MCP lê e escreve UTF-8, com uma linha por mensagem) | `plataforma.saida_utf8`, `servidor_mcp.py` |
| Configuração do Claude Desktop em `~/Library/Application Support/Claude` | `%APPDATA%\Claude` ou, se o Claude Desktop foi instalado como pacote (MSIX), a pasta do pacote | `servidor_mcp.config_claude_desktop` |
| `pcbsim instalar-qemu --compilar` com o Homebrew | O mesmo comando, dentro do MSYS2 (a receita da própria Espressif para o Windows) | `qemu._compile_qemu_windows` |

A simulação é a mesma: com a mesma imagem de firmware, o modo determinístico
(`--deterministico`) dá no Windows exatamente as mesmas escritas nos registos, a mesma
saída série e os mesmos eventos, nos mesmos instantes, que no Linux (é verificado em
cada alteração, ver "Como é verificado").

## Onde o pcbsim procura as ferramentas

Sem configurar nada. As variáveis de sempre (`PCBSIM_KICAD_CLI`, `PCBSIM_NGSPICE`,
`PCBSIM_PIO`, `PCBSIM_ARDUINO_CLI`, `PCBSIM_QEMU`, `PCBSIM_RENODE`) continuam a ganhar.

| Ferramenta | Onde |
|---|---|
| `kicad-cli` | no PATH; `<programas>\KiCad\<versão>\bin` (a versão mais nova primeiro) |
| ngspice (`ngspice.dll`) | `~\.pcbsim\ngspice\lib`; a que vem com o KiCad (`<programas>\KiCad\<versão>\bin`); `C:\Spice64_dll\dll-vs` |
| Modelos 3D do KiCad | `<programas>\KiCad\<versão>\share\kicad\3dmodels` |
| PlatformIO | `Scripts\pio.exe` do mesmo Python; no PATH; `~\.platformio\penv\Scripts` |
| arduino-cli | no PATH; `<programas>\Arduino CLI`; o que vem dentro do Arduino IDE 2 |
| QEMU | `~\.pcbsim\qemu-pcbsim\bin` (com o patch), `~\.pcbsim\qemu\qemu\bin` (o oficial) |
| Renode (STM32) | no PATH; `<programas>\Renode` |

`<programas>` é `C:\Program Files`, `C:\Program Files (x86)` e
`%LOCALAPPDATA%\Programs` (instalações só para o utilizador). O `pcbsim verificar`
mostra o que encontrou.

## Instalar para desenvolver

Com o Python 3.11 ou mais novo (o 3.13 é o que corre nos testes), no PowerShell, na
pasta do repositório:

```powershell
py -m venv $env:USERPROFILE\.venvs\pcb-tester
& $env:USERPROFILE\.venvs\pcb-tester\Scripts\Activate.ps1
pip install -e ".[firmware,dev]"
pcbsim instalar-qemu
pcbsim verificar
```

- `pip install -e ".[firmware,dev]"`: pcbsim, pywebview, PlatformIO e pytest.
- `pcbsim instalar-qemu`: o QEMU oficial da Espressif para o Windows, em `~\.pcbsim\qemu`.
- O QEMU com o patch do pcbsim (entradas, ADC, I2C, SPI, CAN, relógio por passos):
  `pcbsim instalar-qemu --compilar` compila-o dentro do [MSYS2](https://www.msys2.org)
  (em `C:\msys64`, ou `PCBSIM_MSYS2=<pasta>`) e deixa-o em `~\.pcbsim\qemu-pcbsim`. O
  mesmo QEMU, compilado por este comando no GitHub Actions, está na Release
  `windows-qemu-latest` do repositório (`pcbsim-qemu-windows-x86_64.zip`): basta extrair
  a pasta `qemu` do zip para `~\.pcbsim` e mudar-lhe o nome para `qemu-pcbsim`.
- O KiCad é opcional (sem ele usa-se o leitor próprio, só uma folha) e traz o ngspice
  do osciloscópio analógico.
- A janela precisa do WebView2, que vem com o Windows 11 e com o Edge; se faltar, o
  pcbsim diz onde o ir buscar.

Fora da aplicação instalada, a janela sem consola arranca com
`pythonw -m pcbsim.app_win [ficheiro.pcb_sim]`.
Com o pcbsim já aberto, um segundo arranque entrega o ficheiro à janela que está
aberta e sai.

## Como é verificado

Três workflows do GitHub Actions correm em cada alteração, em máquinas Windows
(`windows-2022`) e Linux (a referência), e um quarto põe o Windows ao lado do Mac:

- `windows-qemu`: compila o QEMU com o patch nos dois sistemas com o comando do
  pcbsim e compara-os verificação a verificação (os dispositivos do pcbsim, as
  entradas, o relógio por passos, o firmware do `examples/blink`).
- `windows-tests`: os testes do pcbsim no Linux (com sockets unix e com TCP) e no
  Windows (com o KiCad 9 e com o KiCad 10), com o QEMU, o kicad-cli, o ngspice e o
  Renode a sério; depois, em cada máquina, o `pcbsim simular` do princípio ao fim
  (a lista de eventos tem de ser igual em todas); e, numa máquina Windows, a janela
  a sério, com capturas de ecrã. Essa máquina não tem placa gráfica: a mesma corrida
  faz-se com e sem o vigia do desenho, para comparar.

- `windows-installer`: constrói a aplicação e o instalador (`empacotar/windows/construir.py`)
  e, noutra máquina sem nada do pcbsim, instala-o, vê o que traz, abre um projeto na
  janela, compila o firmware com o PlatformIO da aplicação, simula e desinstala.
- `mac-windows` (quando os seus ficheiros mudam, ou à mão): o mesmo commit num Mac do
  GitHub e no Windows, com o mesmo Python, o mesmo KiCad e as mesmas imagens de firmware.
  Correm os testes, o `pcbsim simular` do princípio ao fim e todos os exemplos: o que a
  janela mostra no Preparar, o que a linha de comandos e o servidor MCP respondem, e
  simulações determinísticas com entradas a mudar a meio. As respostas comparam-se
  ficheiro a ficheiro; nas simulações, os eventos da placa têm de ser os mesmos nos
  mesmos instantes e as linhas da série as mesmas pela mesma ordem (o instante de uma
  linha da série é o da leitura, e pode cair um passo ao lado em qualquer sistema:
  `.github/scripts/pcbsim_events.py`). O Mac é um Intel (macOS 15). Os Macs com Apple
  Silicon do GitHub estão muitas vezes todos ocupados, por isso só entram a pedido
  (correr o workflow à mão com `apple_silicon`, ou `[apple-silicon]` na mensagem do
  commit); aí constrói-se também o PCBSim.app deste ramo (`empacotar/mac/construir.sh`)
  e abre-se como uma pessoa o abre.

Os resultados ficam nas Releases `windows-qemu-latest`, `windows-tests-latest`,
`windows-installer-latest` (esta com o instalador, quando a verificação passa) e
`mac-windows-latest`.

## Limitações conhecidas

- O instalador não tem assinatura digital: o Windows avisa ao abri-lo (ver
  [app-windows.md](app-windows.md)).
- A compilação do firmware é a do PlatformIO e a do arduino-cli, com os limites que
  eles têm no Windows (caminhos muito compridos ou com letras fora do ASCII na pasta do
  utilizador podem falhar nas toolchains).
- Sem placa gráfica, a vista 3D é desenhada pelo processador e fica com os núcleos que
  a simulação não usa: a simulação corre ao ritmo certo, a janela é que fica lenta.
- Fora da aplicação instalada (que a traz já compilada), sem compilador de C (o GCC do
  MinGW-w64) a ponte em C do ngspice não se compila e o osciloscópio analógico usa o
  caminho em Python, mais lento.
