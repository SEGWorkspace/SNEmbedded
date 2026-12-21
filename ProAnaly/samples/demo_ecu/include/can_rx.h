#ifndef CAN_RX_H
#define CAN_RX_H
#include "Std_Types.h"

#define CAN_FRAME_LEN   8u
#define CAN_QUEUE_LEN   4u

typedef struct
{
    uint32 id;
    uint8  dlc;
    uint8  data[CAN_FRAME_LEN];
} CanFrame_t;

extern uint8 g_rxCount;
extern CanFrame_t g_rxQueue[CAN_QUEUE_LEN];

void CanRx_Isr(void);
void CanRx_MainFunction(void);
Std_ReturnType CanRx_GetSpeed(uint16 *speed);

#endif
