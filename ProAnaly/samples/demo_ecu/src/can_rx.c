#include <string.h>
#include "can_rx.h"
#include "sensor.h"

/* Shared with the CAN interrupt but not volatile (SHR-01). */
uint8 g_rxCount = 0u;
CanFrame_t g_rxQueue[CAN_QUEUE_LEN];

static uint8 s_rawFrame[16];
static uint8 s_lastPayload[CAN_FRAME_LEN];

/* Interrupt handler: name matches the *_Isr pattern. */
void CanRx_Isr(void)
{
    if (g_rxCount < CAN_QUEUE_LEN)
    {
        g_rxQueue[g_rxCount].id = 0x123u;
        g_rxQueue[g_rxCount].dlc = 8u;
        /* MEM-03: copies 16 bytes into an 8-byte array. */
        memcpy(g_rxQueue[g_rxCount].data, s_rawFrame, sizeof(s_rawFrame));
        g_rxCount++;
    }
}

void CanRx_MainFunction(void)
{
    uint8 idx;

    for (idx = 0u; idx < g_rxCount; idx++)
    {
        (void)memcpy(s_lastPayload, g_rxQueue[idx].data, CAN_FRAME_LEN);
    }
    g_rxCount = 0u;          /* read-modify-write race with the ISR */
}

Std_ReturnType CanRx_GetSpeed(uint16 *speed)
{
    Std_ReturnType ret = E_NOT_OK;

    if (speed != NULL_PTR)
    {
        *speed = (uint16)(((uint16)s_lastPayload[0] << 8) | s_lastPayload[1]);
        ret = E_OK;
    }
    return ret;
}
