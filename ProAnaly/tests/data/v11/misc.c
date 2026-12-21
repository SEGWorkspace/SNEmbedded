#include <stdint.h>
#include <stdlib.h>

typedef union { uint32_t w; uint8_t b[4]; } Word_t;

static uint8_t s_table[16];
volatile uint32_t g_reg;

int32_t compute(int32_t a);
void use_table(uint8_t idx);
void fill(uint8_t *buf, uint32_t len);

int32_t compute(int32_t a)
{
    if (a > 10) {
        return 1;
    }
    return a;
}

void use_table(uint8_t idx)
{
    s_table[idx] = 1u;                 /* MEM-10 idx from caller, unchecked */
}

void fill(uint8_t *buf, uint32_t len)
{
    uint32_t i;
    for (i = 0u; i < len; i++) {
        buf[i] = 0u;
    }
}

void misc(int32_t s, uint32_t u, uint32_t mode)
{
    uint8_t local[8];
    uint8_t *p = (uint8_t *)malloc(8u);
    uint32_t *r = (uint32_t *)0x40001000u;
    compute(3);                          /* 17.7 discarded */
    if (s < u) {                         /* 10.4 sign mix */
        g_reg = 1u;
    }
    if (u) {                             /* 14.4 */
        g_reg = 2u;
    } else if (mode == 2u) {
        g_reg = 3u;
    }                                    /* 15.7 */
    switch (mode) {
    case 0u:
        g_reg = 4u;                      /* 16.3 fall through */
    case 1u:
        g_reg = 5u;
        break;
    default:
        break;
    }
    p[0] = 1u;                           /* PTR-01 */
    free(p);
    p[1] = 2u;                           /* PTR-03 */
    free(p);                             /* PTR-04 */
    use_table(20u);                      /* MEM-09 */
    fill(local, 16u);                    /* MEM-09 length */
    *r = 1u;
    (void)compute(4);
}
