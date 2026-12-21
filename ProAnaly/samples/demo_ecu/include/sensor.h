#ifndef SENSOR_H
#define SENSOR_H
#include "Std_Types.h"

#define SENSOR_COUNT     10u
#define FILTER_DEPTH     4u
#define CLAMP(x, lo, hi) (((x) < (lo)) ? (lo) : (((x) > (hi)) ? (hi) : (x)))

extern uint16 g_vehicleSpeed;

void   Sensor_Init(void);
void   Sensor_MainFunction(void);
uint16 Sensor_Average(const uint16 *values, uint8 count);
uint16 Sensor_Scale(uint16 raw, uint16 divisor);

#endif
