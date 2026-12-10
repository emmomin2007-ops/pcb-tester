# PCBSim para Windows (instalador)

A aplicação para o Windows 10 e 11 (x64): instala-se como qualquer programa e abre-se
pelo menu Iniciar, sem Python nem linha de comandos. É o equivalente ao `PCBSim.app`
([app-mac.md](app-mac.md)); o que muda no Windows por dentro está em [windows.md](windows.md).

## Descarregar do GitHub

O workflow `windows-installer` (`.github/workflows/windows-installer.yml`) constrói a
aplicação numa máquina Windows do GitHub Actions, instala-a noutra máquina, usa-a e só
então publica o instalador:

- **Release `windows-installer-latest`**: em cada alteração ao código ou ao
  empacotamento (ou à mão, em Actions → windows-installer → Run workflow); cada corrida
  substitui a anterior. Traz o `PCBSim-<versão>-setup.exe` e o relatório da verificação
  (`installer-check.json`, capturas de ecrã `installer-app-*.png`).
- **Release `v<versão>`**: ao fazer push de uma tag igual à versão do `pyproject.toml`.

O QEMU com o patch vem do workflow `windows-qemu` (a compilação guardada, ou a Release
`windows-qemu-latest`).

## Instalar

Abre o `PCBSim-<versão>-setup.exe`. Instala-se só para o teu utilizador, sem pedir
permissões de administrador: a aplicação fica em `%LOCALAPPDATA%\Programs\PCBSim`, com
um atalho no menu Iniciar, e os ficheiros `.pcb_sim` passam a abrir-se no PCBSim com
duplo clique (também se pode arrastar uma pasta de projeto para o ícone).

O instalador não tem assinatura digital (não há certificado). Da primeira vez o Windows
mostra "O Windows protegeu o seu PC": **Mais informações** e depois **Executar mesmo
assim**.

A janela usa o WebView2 da Microsoft (o motor do Edge), que vem com o Windows 11 e com
o Edge. Se faltar, o instalador instala-o (precisa de Internet).

Sem perguntas, para instalar em várias máquinas:

```powershell
.\PCBSim-0.1.0-setup.exe /VERYSILENT /SUPPRESSMSGBOXES /NORESTART
```

Desinstalar: Definições → Aplicações → PCBSim. Os projetos (`Documentos\pcbsim-placas`),
o que o pcbsim guardou (`~\.pcbsim`), as toolchains (`~\.platformio`) e o registo ficam
onde estão.

## O que vai dentro e o que fica fora

| Dentro da aplicação | Fora (descarregado na primeira vez, partilhado com o pcbsim da linha de comandos) |
|---|---|
| Python 3.13 (python-build-standalone) | Toolchain e plataforma ESP32 do PlatformIO (`~\.platformio`, ~2,5 GB) |
| pcbsim, pywebview, PlatformIO (o programa) | Core esp32 do arduino-cli; a aplicação instala-o sozinha se faltar |
| QEMU da Espressif com o patch do pcbsim (um só programa, sem DLL) | Modelos 3D (`~\.pcbsim\modelos3d`) e os do KiCad instalado |
| arduino-cli | KiCad (opcional: sem ele usa-se o leitor próprio, só uma folha) |
| ngspice como biblioteca (`ngspice.dll`, a que o KiCad distribui, com os modelos XSPICE) | WebView2 (o do Windows; o instalador instala-o se faltar) |
| A ponte em C do ngspice, já compilada | |

As licenças do que vai dentro estão em `TERCEIROS.txt`, na pasta da aplicação.

## Construir no Windows

Na pasta do repositório:

```powershell
python empacotar\windows\construir.py $env:USERPROFILE\Downloads\PCB_SIM
```

Dá a pasta `PCBSim` (a aplicação) e o `PCBSim-<versão>-setup.exe` nessa pasta. Sem
pasta, a saída vai para `dist\`. Precisa de:

- `uv` (traz o Python que vai para dentro da aplicação) e do Pillow (desenha o ícone):
  `pip install uv pillow`;
- o GCC do MinGW-w64 (`gcc` e `windres`), para o `PCBSim.exe` e para a ponte em C;
- o [Inno Setup 6](https://jrsoftware.org/isdl.php), para o instalador;
- o QEMU com o patch já compilado (`pcbsim instalar-qemu --compilar`, ou
  `PCBSIM_QEMU=<qemu-system-xtensa.exe>`; o da Release `windows-qemu-latest` serve);
- o `arduino-cli` (no PATH, ou `PCBSIM_ARDUINO_CLI`);
- o ngspice: o do KiCad instalado, ou `PCBSIM_NGSPICE_DIR=<pasta com bin\ngspice.dll e lib\ngspice>`.

No fim, o `construir.py` arranca o que construiu (o `PCBSim.exe`, o QEMU, o pio, o
arduino-cli, o ngspice e a ponte em C), só com o que está dentro da pasta.

## Como funciona

- `PCBSim.exe` é um lançador em C (`empacotar/windows/lancador.c`) que carrega o Python
  da pasta `python` e corre `pcbsim.app_win`; com opções do Python (`-m`, `-c`)
  porta-se como o `pythonw`. É ele o processo da aplicação: o Windows mostra o nome e o
  ícone do PCBSim na barra de tarefas e no Gestor de Tarefas.
- `src/pcbsim/app_win.py`: recebe o `.pcb_sim` do Explorador e abre a janela única no
  Preparar desse projeto; sem ficheiro, no Início. Com o PCBSim já aberto, um segundo
  arranque entrega o ficheiro à janela que está aberta e sai. Tudo o que o pcbsim
  escreve fica em `%LOCALAPPDATA%\pcbsim\Logs\pcbsim.log`.
- `ferramentas\bin\pio.exe` (`empacotar/windows/pio.c`) é o PlatformIO com o Python da
  aplicação (`python -m platformio`); se a compilação for cancelada, os compiladores
  param com ele.
- O instalador (`empacotar/windows/PCBSim.iss`, Inno Setup) regista a extensão
  `.pcb_sim`, cria o atalho e, se for preciso, instala o WebView2.

### Ligar a aplicação ao Claude Desktop (MCP)

Como no macOS: no Início, em **IA (Claude Desktop)**, o botão **Ligar ao Claude
Desktop** escreve a entrada `pcbsim` na configuração do Claude Desktop com o Python da
aplicação (`…\PCBSim\python\python.exe -m pcbsim mcp`). Arrancado assim, o pcbsim usa
as ferramentas da aplicação (o QEMU, o pio, o ngspice). Depois, sai do Claude Desktop
(ícone ao pé do relógio → Sair) e volta a abri-lo.

## Assinatura

Não há (um certificado custa dinheiro). O Windows avisa ao abrir o instalador; a
aplicação instalada abre sem avisos.
