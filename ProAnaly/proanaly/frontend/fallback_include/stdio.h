#ifndef PROANALY_STDIO_H
#define PROANALY_STDIO_H
#include <stddef.h>
#include <stdarg.h>
typedef struct _proanaly_FILE FILE;
extern FILE *stdin, *stdout, *stderr;
int printf(const char *fmt, ...);
int fprintf(FILE *f, const char *fmt, ...);
int sprintf(char *dst, const char *fmt, ...);
int snprintf(char *dst, size_t n, const char *fmt, ...);
int vsnprintf(char *dst, size_t n, const char *fmt, va_list ap);
int puts(const char *s);
int putchar(int c);
#endif
