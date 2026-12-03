# PCBSim.app (macOS)

App para uso interno: abre-se com duplo clique, sem venv nem Terminal.

## Construir

```sh
empacotar/mac/construir.sh            # saída em dist/
empacotar/mac/construir.sh ~/Downloads/PCB_SIM
```

Dá `PCBSim.app` e `PCBSim-<versão>.dmg` (Apple Silicon). Precisa de `uv`, das
Xcode Command Line Tools, do `arduino-cli` e do QEMU com o patch já compilado
(`pcbsim instalar-qemu --compilar`). Demora cerca de um minuto.

## O que vai dentro e o que fica fora

| Dentro do .app | Fora (descarregado na primeira vez, partilhado com o pcbsim da linha de comandos) |
|---|---|
| Python 3.14 (python-build-standalone) | Toolchain e plataforma ESP32 do PlatformIO (`~/.platformio`, ~2,5 GB) |
| pcbsim, pywebview, PlatformIO (o programa) | Core esp32 do arduino-cli (`~/Library/Arduino15`); a app instala-o sozinha se faltar |
| QEMU da Espressif com o patch do pcbsim e as bibliotecas do Homebrew | Modelos 3D (`~/.pcbsim/modelos3d`) e os do KiCad instalado |
| arduino-cli | KiCad (opcional: sem ele usa-se o leitor próprio, só uma folha) |

A toolchain fica fora porque é enorme, muda com a versão da placa e o PlatformIO
e o arduino-cli já a gerem sozinhos.

## Como funciona

- `Contents/MacOS/PCBSim` é um lançador em C (`empacotar/mac/lancador.c`) que
  carrega o Python do .app e corre `pcbsim.app_mac`.
- `src/pcbsim/app_mac.py`: recebe o `.pcb_sim` do Finder (sem ficheiro, mostra a
  janela Início com a lista de projetos, ver `docs/app-projetos.md`),
  mostra o progresso da compilação numa janela, passa ao `pcbsim simular` e mostra
  os erros num alerta. Tudo o que o pcbsim escreve fica em
  `~/Library/Logs/pcbsim/pcbsim.log`.
- O `Info.plist` regista a extensão `.pcb_sim` (duplo clique abre a app; também
  se pode arrastar uma pasta de projeto para o ícone).

## Assinatura

Só ad hoc (sem conta de programador da Apple). No Mac onde foi construída abre
logo. Noutro Mac, depois de copiar do .dmg, o macOS bloqueia-a da primeira vez:
Definições do Sistema → Privacidade e segurança → "Abrir mesmo assim", ou
`xattr -dr com.apple.quarantine /Applications/PCBSim.app`.
