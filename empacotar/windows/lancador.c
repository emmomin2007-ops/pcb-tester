/* Executável do PCBSim no Windows: o interpretador do Python que vem na pasta `python`, ao lado.
 *
 * Sem argumentos, ou só com ficheiros, corre `python -m pcbsim.app_win`; com opções do Python
 * (-m, -c, ...) porta-se como o `pythonw`. É o que o lançador do macOS faz (empacotar/mac/lancador.c).
 * É um programa sem consola, com o nome e o ícone do PCBSim: o Windows vê o processo como o
 * PCBSim (barra de tarefas, "Abrir com", Gestor de Tarefas) e a janela fica com o ícone dele.
 *
 * O Python carrega-se da DLL (python3XX.dll) que está na pasta `python`; este programa só
 * depende do Windows.
 */
#include <windows.h>
#include <shellapi.h>
#include <stdlib.h>
#include <wchar.h>

#define MAXIMO 32768

typedef int (*py_main_t)(int, wchar_t **);

static int erro(const wchar_t *texto) {
    MessageBoxW(NULL, texto, L"PCBSim", MB_OK | MB_ICONERROR | MB_SETFOREGROUND);
    return 1;
}

static void variavel(const wchar_t *nome, const wchar_t *valor) {
    /* Para o Windows e para a biblioteca de C: o Python lê as variáveis pela segunda. */
    SetEnvironmentVariableW(nome, valor);
    _wputenv_s(nome, valor ? valor : L"");
}

int WINAPI wWinMain(HINSTANCE instancia, HINSTANCE anterior, PWSTR linha, int mostrar) {
    static wchar_t aqui[MAXIMO], casa[MAXIMO], padrao[MAXIMO], dll[MAXIMO], texto[MAXIMO + 256];
    WIN32_FIND_DATAW achado;
    HANDLE procura;
    HMODULE python;
    py_main_t py_main;
    wchar_t **argv, **args, *barra;
    int argc, n_args = 0, i;
    DWORD n;
    (void)instancia;
    (void)anterior;
    (void)linha;
    (void)mostrar;

    n = GetModuleFileNameW(NULL, aqui, MAXIMO);
    if (n == 0 || n >= MAXIMO) return erro(L"O PCBSim n\u00e3o sabe onde est\u00e1 instalado.");
    barra = wcsrchr(aqui, L'\\');
    if (barra) *barra = L'\0';
    _snwprintf(casa, MAXIMO, L"%ls\\python", aqui);
    _snwprintf(padrao, MAXIMO, L"%ls\\python3*.dll", casa);
    dll[0] = L'\0';
    procura = FindFirstFileW(padrao, &achado);
    if (procura != INVALID_HANDLE_VALUE) {
        do { /* a python3.dll só reencaminha para a python3XX.dll: quer-se a segunda */
            if (_wcsicmp(achado.cFileName, L"python3.dll") != 0) {
                _snwprintf(dll, MAXIMO, L"%ls\\%ls", casa, achado.cFileName);
                break;
            }
        } while (FindNextFileW(procura, &achado));
        FindClose(procura);
    }
    if (!dll[0]) {
        _snwprintf(texto, MAXIMO + 256, L"Falta o Python do PCBSim em\n%ls\n\nInstala o PCBSim outra vez.", casa);
        return erro(texto);
    }

    variavel(L"PYTHONHOME", casa);
    variavel(L"PYTHONNOUSERSITE", L"1");
    variavel(L"PYTHONDONTWRITEBYTECODE", L"1"); /* não escrever na pasta da aplicação */
    variavel(L"PYTHONPATH", NULL);

    python = LoadLibraryExW(dll, NULL, LOAD_WITH_ALTERED_SEARCH_PATH);
    py_main = python ? (py_main_t)(void *)GetProcAddress(python, "Py_Main") : NULL;
    if (!py_main) {
        _snwprintf(texto, MAXIMO + 256, L"O Python do PCBSim n\u00e3o carregou (erro %lu do Windows):\n%ls\n\nInstala o PCBSim outra vez.",
                   GetLastError(), dll);
        return erro(texto);
    }

    argv = CommandLineToArgvW(GetCommandLineW(), &argc);
    if (!argv) return erro(L"O PCBSim n\u00e3o conseguiu ler a linha de comandos.");
    /* Sem opções do Python (-m, -c, ...): é a aplicação, com os ficheiros a abrir, se os houver. */
    if (argc <= 1 || argv[1][0] != L'-') {
        args = calloc((size_t)argc + 3, sizeof(wchar_t *));
        if (!args) return erro(L"O PCBSim ficou sem mem\u00f3ria ao arrancar.");
        args[n_args++] = argv[0];
        args[n_args++] = L"-m";
        args[n_args++] = L"pcbsim.app_win";
        for (i = 1; i < argc; i++) args[n_args++] = argv[i];
        return py_main(n_args, args);
    }
    return py_main(argc, argv);
}
