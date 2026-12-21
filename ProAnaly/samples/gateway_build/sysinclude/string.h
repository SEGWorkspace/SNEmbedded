#ifndef STRING_H
#define STRING_H
/* Minimal string.h for the bare-metal demo build. */
typedef unsigned int size_t;
void *memcpy(void *d, const void *s, size_t n);
void *memset(void *d, int c, size_t n);
#endif
