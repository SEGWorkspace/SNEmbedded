#ifndef COM_H
#define COM_H
#include "Std_Types.h"
#define ComConf_ComSignal_VehicleSpeed  0u
#define ComConf_ComSignal_BrakeRequest  1u
#define ComConf_ComSignal_BrakeTorque   2u
uint8 Com_ReceiveSignal(uint16 SignalId, void *SignalDataPtr);
uint8 Com_SendSignal(uint16 SignalId, const void *SignalDataPtr);
#endif
