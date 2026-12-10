; Instalador do PCBSim para o Windows (Inno Setup 6). Quem o compila é o construir.py:
;
;   ISCC /DVersao=0.1.0 /DVersao4=0.1.0.0 /DPasta=<pasta da aplicação> /DSaida=<pasta de saída>
;        /DWebView2=<MicrosoftEdgeWebview2Setup.exe> /DIcone=<PCBSim.ico> PCBSim.iss
;
; Instala só para o utilizador, sem pedir permissões de administrador: a aplicação em
; %LOCALAPPDATA%\Programs\PCBSim, o atalho no menu Iniciar e os .pcb_sim a abrir no PCBSim
; (o que o Info.plist faz no macOS). Se o Windows não tiver o WebView2, instala-o.

#ifndef Versao
  #error Falta /DVersao=<versão>
#endif
#ifndef Pasta
  #error Falta /DPasta=<pasta da aplicação>
#endif

[Setup]
AppId={{6E0C7A52-3B1D-4C8E-9A57-2F4B8D1E6C03}
AppName=PCBSim
AppVersion={#Versao}
AppVerName=PCBSim {#Versao}
AppPublisher=pcbsim
AppPublisherURL=https://github.com/rafaelandresmaio2005-ui/pcb-tester
AppSupportURL=https://github.com/rafaelandresmaio2005-ui/pcb-tester/issues
VersionInfoVersion={#Versao4}
DefaultDirName={autopf}\PCBSim
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64
MinVersion=10.0.17763
OutputDir={#Saida}
OutputBaseFilename=PCBSim-{#Versao}-setup
SetupIconFile={#Icone}
UninstallDisplayIcon={app}\PCBSim.exe
UninstallDisplayName=PCBSim {#Versao}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ShowLanguageDialog=auto
ChangesAssociations=yes
CloseApplications=yes
RestartApplications=no
; As datas dos ficheiros ficam iguais em qualquer fuso horário.
TimeStampsInUTC=yes

[Languages]
Name: "pt"; MessagesFile: "compiler:Languages\Portuguese.isl"
Name: "en"; MessagesFile: "compiler:Default.isl"

[CustomMessages]
pt.Projeto=Projeto pcbsim
en.Projeto=pcbsim project
pt.WebView2=A instalar o WebView2 da Microsoft (o motor da janela)...
en.WebView2=Installing Microsoft's WebView2 (the engine of the window)...

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "{#Pasta}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#WebView2}"; DestDir: "{tmp}"; DestName: "MicrosoftEdgeWebview2Setup.exe"; Flags: deleteafterinstall; Check: FaltaWebView2

[Icons]
Name: "{autoprograms}\PCBSim"; Filename: "{app}\PCBSim.exe"; AppUserModelID: "pcbsim.PCBSim"
Name: "{autodesktop}\PCBSim"; Filename: "{app}\PCBSim.exe"; AppUserModelID: "pcbsim.PCBSim"; Tasks: desktopicon

[Registry]
; Os .pcb_sim abrem no PCBSim (duplo clique e "Abrir com").
Root: HKA; Subkey: "Software\Classes\.pcb_sim"; ValueType: string; ValueName: ""; ValueData: "PCBSim.Projeto"; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\.pcb_sim\OpenWithProgids"; ValueType: string; ValueName: "PCBSim.Projeto"; ValueData: ""; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\PCBSim.Projeto"; ValueType: string; ValueName: ""; ValueData: "{cm:Projeto}"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\PCBSim.Projeto\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\PCBSim.exe,0"
Root: HKA; Subkey: "Software\Classes\PCBSim.Projeto\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\PCBSim.exe"" ""%1"""
Root: HKA; Subkey: "Software\Classes\Applications\PCBSim.exe"; ValueType: string; ValueName: "FriendlyAppName"; ValueData: "PCBSim"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\Applications\PCBSim.exe\SupportedTypes"; ValueType: string; ValueName: ".pcb_sim"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\Applications\PCBSim.exe\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\PCBSim.exe"" ""%1"""

[Run]
Filename: "{tmp}\MicrosoftEdgeWebview2Setup.exe"; Parameters: "/silent /install"; StatusMsg: "{cm:WebView2}"; Check: FaltaWebView2; Flags: waituntilterminated
Filename: "{app}\PCBSim.exe"; Description: "{cm:LaunchProgram,PCBSim}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; O que aparecer nestas pastas depois de instalar (não devia aparecer nada) sai com a aplicação.
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\ferramentas"

[Code]
function TemWebView2(const Raiz: Integer; const Chave: String): Boolean;
var
  Versao: String;
begin
  Result := RegQueryStringValue(Raiz, Chave, 'pv', Versao) and (Versao <> '') and (Versao <> '0.0.0.0');
end;

{ O mesmo que o pcbsim vê (plataforma.tem_webview2): o WebView2 instalado para todos ou só para este utilizador. }
function FaltaWebView2: Boolean;
begin
  Result := not (TemWebView2(HKLM, 'SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}')
    or TemWebView2(HKLM, 'SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}')
    or TemWebView2(HKCU, 'Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}'));
end;
