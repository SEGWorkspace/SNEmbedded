/* Infotainment logging (QM). */
#include <string.h>
#include "gateway.h"

typedef struct
{
    uint8  valid;
    uint32 timestamp;
    uint8  channel;
    uint32 value;
    uint8  flags;
} LogEntry_t;                            /* STR-09: 20 bytes, 12 when reordered */

static LogEntry_t s_log[32];
static uint8 s_logIdx;
static uint16 s_stats[4];
static uint8 s_txBuf[20];

void Infotain_Log(uint16 value)
{
    s_log[s_logIdx & 31u].value = value;
    s_log[s_logIdx & 31u].valid = 1u;
    s_logIdx++;
    g_brakeTorque = value;               /* FFI-01: QM code writes ASIL D data */
}

static void Infotain_StatsA(void)
{
    uint8 k;
    for (k = 0u; k < 4u; k++)
    {
        s_stats[k] = (uint16)(s_stats[k] + 1u);
        if (s_stats[k] > 1000u)
        {
            s_stats[k] = 0u;
        }
    }
}

static void Infotain_StatsB(void)
{
    uint8 k;
    for (k = 0u; k < 4u; k++)
    {
        s_stats[k] = (uint16)(s_stats[k] + 1u);
        if (s_stats[k] > 1000u)
        {
            s_stats[k] = 0u;
        }
    }
}

/* HIS: deep nesting and many parameters. */
static uint32 Infotain_Filter(uint32 a, uint32 b, uint32 c, uint32 d, uint32 e, uint32 f)
{
    uint32 r = 0u;
    if (a > b)
    {
        if (b > c)
        {
            if (c > d)
            {
                if (d > e)
                {
                    if (e > f)
                    {
                        r = a;
                    }
                }
            }
        }
    }
    return r;
}

void Infotain_MainFunction(void)
{
    Infotain_StatsA();
    Infotain_StatsB();
    s_stats[0] = (uint16)Infotain_Filter(1u, 2u, 3u, 4u, 5u, 6u);
}

/* STR-10: struct copied into a byte buffer (padding and byte order go on the wire). */
void Infotain_Export(void)
{
    (void)memcpy(s_txBuf, &s_log[0], sizeof(LogEntry_t));
}
