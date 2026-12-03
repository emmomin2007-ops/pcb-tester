/* Executável do PCBSim.app: o interpretador do Python que vem no .app.
 *
 * Sem argumentos, ou só com ficheiros, corre `python -m pcbsim.app_mac`; com
 * opções do Python (-m, -c, ...) porta-se como o `python` (o pcbsim usa-o para recomeçar com outro
 * projeto). Está em Contents/MacOS para o macOS ver o processo como o PCBSim.app
 * (nome, ícone, ficheiros abertos no Finder).
 */
#include <Python.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

int main(int argc, char **argv) {
    char exe[PATH_MAX], real[PATH_MAX], casa[PATH_MAX + 32], casa_real[PATH_MAX];
    uint32_t n = sizeof exe;
    if (_NSGetExecutablePath(exe, &n) != 0 || realpath(exe, real) == NULL) {
        fprintf(stderr, "PCBSim: não sei onde estou\n");
        return 1;
    }
    char *barra = strrchr(real, '/');
    if (barra) *barra = '\0';
    snprintf(casa, sizeof casa, "%s/../Resources/python", real);
    if (realpath(casa, casa_real) == NULL) {
        fprintf(stderr, "PCBSim: falta o Python em %s\n", casa);
        return 1;
    }
    setenv("PYTHONHOME", casa_real, 1);
    setenv("PYTHONNOUSERSITE", "1", 1);
    setenv("PYTHONDONTWRITEBYTECODE", "1", 1); /* não mexer no .app assinado */
    unsetenv("PYTHONPATH");

    /* Sem opções do Python (-m, -c, ...): é a app, com os ficheiros a abrir, se os houver. */
    if (argc <= 1 || argv[1][0] != '-' || strncmp(argv[1], "-psn_", 5) == 0) {
        char **args = calloc((size_t)argc + 3, sizeof(char *));
        int n_args = 0;
        args[n_args++] = argv[0];
        args[n_args++] = "-m";
        args[n_args++] = "pcbsim.app_mac";
        for (int i = 1; i < argc; i++)
            if (strncmp(argv[i], "-psn_", 5) != 0) args[n_args++] = argv[i];
        return Py_BytesMain(n_args, args);
    }
    return Py_BytesMain(argc, argv);
}
