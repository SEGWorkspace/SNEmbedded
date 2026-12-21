#ifndef GATEWAY_H
#define GATEWAY_H
#include "ComStack_Types.h"

extern uint16 g_brakeTorque;          /* ASIL D data, owned by the brake module */

void CanGw_RxIndication(PduIdType PduId, const PduInfoType *PduInfoPtr);
void CanGw_MainFunction(void);
Std_ReturnType Brake_Check(void);
Std_ReturnType Brake_SetMode(uint8 mode);
void Brake_MainFunction(void);
void Infotain_Log(uint16 value);
void Infotain_MainFunction(void);
#endif
