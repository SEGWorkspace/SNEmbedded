#ifndef DIAG_H
#define DIAG_H
#include "Std_Types.h"

#define DIAG_DTC_COUNT   16u
#define DIAG_LOG_LEN     32u

void   Diag_Init(void);
void   Diag_MainFunction(void);
uint32 Diag_Checksum(const uint8 *data, uint32 len);
uint8 *Diag_GetScratch(void);

#endif
