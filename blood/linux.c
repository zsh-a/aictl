#include <stdlib.h>
#include <unistd.h>

// Replace this process rather than waiting in a parent. Arguments are NUL-separated.
int gp_exec(const char *data, size_t len) {
    if (!len || data[len - 1]) return -1;
    size_t count = 0;
    for (size_t i = 0; i < len; i++) count += data[i] == 0;
    char **args = calloc(count + 1, sizeof(*args));
    if (!args) return -1;
    size_t j = 0;
    for (size_t i = 0; i < len; i++)
        if (!i || !data[i - 1]) args[j++] = (char *)data + i;
    execvp(args[0], args);
    free(args);
    return -1;
}
