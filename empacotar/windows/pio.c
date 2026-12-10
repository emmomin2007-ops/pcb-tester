/* pio.exe (e platformio.exe): o PlatformIO com o Python do PCBSim, `python -m platformio`,
 * como o `pio` que vai dentro do PCBSim.app. Está em ferramentas\bin; o Python está em ..\..\python.
 *
 * Os argumentos passam tal e qual. Se este programa for parado (o pcbsim cancela uma compilação
 * com `kill`), o Python e os compiladores que ele lançou param com ele (job object).
 */
#include <windows.h>
#include <stdio.h>
#include <wchar.h>

#define MAXIMO 32768

static BOOL WINAPI esperar(DWORD tipo) {
    (void)tipo;
    return TRUE; /* o Ctrl+C é para o Python; este programa espera por ele */
}

int wmain(void) {
    static wchar_t aqui[MAXIMO], python[MAXIMO], linha[MAXIMO];
    STARTUPINFOW si;
    PROCESS_INFORMATION pi;
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION limites;
    HANDLE job;
    DWORD codigo = 127, n;
    wchar_t *resto, *barra;

    n = GetModuleFileNameW(NULL, aqui, MAXIMO);
    if (n == 0 || n >= MAXIMO) return 127;
    barra = wcsrchr(aqui, L'\\');
    if (barra) *barra = L'\0';
    _snwprintf(python, MAXIMO, L"%ls\\..\\..\\python\\python.exe", aqui);
    python[MAXIMO - 1] = L'\0';

    /* O resto da linha de comandos, tal e qual (sem o nome deste programa). */
    resto = GetCommandLineW();
    if (*resto == L'"') {
        resto++;
        while (*resto && *resto != L'"') resto++;
        if (*resto) resto++;
    } else {
        while (*resto && *resto != L' ' && *resto != L'\t') resto++;
    }
    while (*resto == L' ' || *resto == L'\t') resto++;
    if (wcslen(python) + wcslen(resto) + 32 >= MAXIMO) {
        fwprintf(stderr, L"pio: linha de comandos demasiado comprida\n");
        return 127;
    }
    _snwprintf(linha, MAXIMO, L"\"%ls\" -m platformio %ls", python, resto);

    job = CreateJobObjectW(NULL, NULL);
    if (job) {
        ZeroMemory(&limites, sizeof limites);
        limites.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        SetInformationJobObject(job, JobObjectExtendedLimitInformation, &limites, sizeof limites);
    }
    ZeroMemory(&si, sizeof si);
    si.cb = sizeof si;
    SetConsoleCtrlHandler(esperar, TRUE);
    if (!CreateProcessW(python, linha, NULL, NULL, TRUE, CREATE_SUSPENDED, NULL, NULL, &si, &pi)) {
        fwprintf(stderr, L"pio: o Python do PCBSim nao arrancou (erro %lu do Windows): %ls\n", GetLastError(), python);
        return 127;
    }
    if (job) AssignProcessToJobObject(job, pi.hProcess);
    ResumeThread(pi.hThread);
    WaitForSingleObject(pi.hProcess, INFINITE);
    GetExitCodeProcess(pi.hProcess, &codigo);
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
    return (int)codigo;
}
