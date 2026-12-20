/* Defect-free code: ProAnaly should report nothing above Low here. */
#include <stdint.h>
#include <string.h>

#define BUF_LEN 8u

static volatile uint8_t s_isrFlag;
static uint8_t s_buf[BUF_LEN];
static const uint16_t k_table[4] = { 1u, 2u, 3u, 4u };

void Timer_Isr(void)
{
    s_isrFlag = 1u;
}

static uint16_t Lookup(uint8_t idx)
{
    uint16_t v = 0u;
    if (idx < 4u)
    {
        v = k_table[idx];
    }
    else
    {
        v = k_table[0];
    }
    return v;
}

static uint16_t Ratio(uint16_t a, uint16_t b)
{
    uint16_t r;
    if (b == 0u)
    {
        r = 0u;
    }
    else
    {
        r = a / b;
    }
    return r;
}

int main(void)
{
    uint8_t i;
    uint8_t tmp[BUF_LEN];
    uint16_t sum = 0u;

    for (i = 0u; i < BUF_LEN; i++)
    {
        tmp[i] = i;
    }
    (void)memcpy(s_buf, tmp, sizeof(s_buf));
    for (i = 0u; i < 4u; i++)
    {
        sum = (uint16_t)(sum + Lookup(i));
    }
    sum = Ratio(sum, (uint16_t)s_buf[1]);
    while (s_isrFlag == 0u)
    {
    }
    return (int)sum;
}
