#include <stdlib.h>
#include <string.h>
#include "diag.h"
#include "sensor.h"

static uint8  s_dtcStatus[DIAG_DTC_COUNT];
static uint8  s_log[DIAG_LOG_LEN];
static uint8 *s_heapBuf = NULL_PTR;
static uint8 *s_lastScratch;

void Diag_Init(void)
{
    uint8 i;

    /* MEM-08: dynamic memory. */
    s_heapBuf = (uint8 *)malloc(64u);

    for (i = 0u; i < DIAG_DTC_COUNT; i++)
    {
        s_dtcStatus[i] = 0u;
    }
}

/* STR-01: recursive checksum. */
uint32 Diag_Checksum(const uint8 *data, uint32 len)
{
    if (len == 0u)
    {
        return 0u;
    }
    return data[0] + Diag_Checksum(&data[1], len - 1u);
}

uint8 *Diag_GetScratch(void)
{
    uint8 scratch[DIAG_LOG_LEN];

    scratch[0] = s_log[0];
    s_lastScratch = scratch;             /* MEM-06: local address stored in a static */
    return scratch;                      /* MEM-06: returns address of a local */
}

static void Diag_ShiftLog(void)
{
    uint8 i;
    uint8 j;
    sint32 k;
    uint8 u;

    /* MEM-04: source and destination overlap. */
    memcpy(&s_log[1], &s_log[0], 16u);

    /* LOOP-03: inner loop reuses the outer counter. */
    for (i = 0u; i < 4u; i++)
    {
        for (i = 0u; i < 8u; i++)
        {
            s_log[i] = 0u;
        }
    }

    /* LOOP-02: counter changed in the body. */
    for (j = 0u; j < 10u; j++)
    {
        if (s_log[j] == 0xFFu)
        {
            j += 2u;
        }
    }

    /* LOOP-04: unsigned counter is always >= 0. */
    for (u = 10u; u >= 0u; u--)
    {
        s_log[u] = 0u;
    }

    for (k = 0; k < 4; k++)
    {
        s_log[k] = (uint8)k;
    }
}

void Diag_MainFunction(void)
{
    uint8 mode = s_dtcStatus[0];

    switch (mode)                        /* STR-04: no default */
    {
        case 0u:
            Diag_ShiftLog();
            break;
        case 1u:
            (void)Diag_Checksum(s_log, DIAG_LOG_LEN);
            break;
    }

    if (g_vehicleSpeed > 250u)
        goto fault;                      /* STR-04: goto, missing braces */

    if (s_heapBuf != NULL_PTR)
    {
        free(s_heapBuf);
        s_heapBuf = NULL_PTR;
    }
    return;

fault:
    s_dtcStatus[1] = 1u;
}
