/* Generated-RTE style API for the SpeedMonitor software component (demo). */
#ifndef RTE_SPEEDMONITOR_H
#define RTE_SPEEDMONITOR_H
#include "Std_Types.h"

Std_ReturnType Rte_Read_VehicleSpeed_Speed(uint16 *data);
Std_ReturnType Rte_Write_SpeedWarning_Level(uint8 data);
Std_ReturnType Rte_Write_SpeedStatus_Flags(uint32 data);
Std_ReturnType Rte_Write_VehicleSpeed_Speed(uint16 data);

#endif
