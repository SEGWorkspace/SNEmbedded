/* Stand-ins for the BSW and C library so the demo links into a Cortex-M image for the WCET analysis. */
#include <string.h>
void *memcpy(void *d, const void *s, size_t n) { unsigned char *a = d; const unsigned char *b = s; while (n--) { *a++ = *b++; } return d; }
unsigned char Det_ReportError(unsigned short m, unsigned char i, unsigned char a, unsigned char e) { (void)m; (void)i; (void)a; (void)e; return 0u; }
unsigned char Com_ReceiveSignal(unsigned short id, void *p) { (void)id; *(unsigned short *)p = 0u; return 0u; }
unsigned char Com_SendSignal(unsigned short id, const void *p) { (void)id; (void)p; return 0u; }
