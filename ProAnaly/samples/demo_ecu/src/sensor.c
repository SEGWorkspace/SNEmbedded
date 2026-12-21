#include "sensor.h"
#include "can_rx.h"

uint16 g_vehicleSpeed = 0u;
static uint16 s_samples[SENSOR_COUNT];
static uint16 s_filter[FILTER_DEPTH];
static const uint16 s_gain[SENSOR_COUNT] = { 10u, 10u, 11u, 11u, 12u, 12u, 13u, 13u, 14u, 14u };
static uint16 s_calibration = 100u;      /* never written: could be const */

void Sensor_Init(void)
{
    uint8 i;

    /* MEM-02: '<=' runs one element past the end of s_samples. */
    for (i = 0u; i <= SENSOR_COUNT; i++)
    {
        s_samples[i] = 0u;
    }

    /* Correct loop: no finding expected. */
    for (i = 0u; i < FILTER_DEPTH; i++)
    {
        s_filter[i] = 0u;
    }
}

uint16 Sensor_Average(const uint16 *values, uint8 count)
{
    uint32 sum = 0u;
    uint8 n;

    for (n = 0u; n < count; n++)
    {
        sum += values[n];
    }
    return (uint16)(sum / count);        /* INT-03: count not checked for zero */
}

uint16 Sensor_Scale(uint16 raw, uint16 divisor)
{
    uint16 result;

    if (divisor != 0u)
    {
        result = raw / divisor;          /* checked: no finding */
    }
    else
    {
        result = 0u;
    }
    return result;
}

static void Sensor_Calibrate(void)
{
    uint8 step;
    float32 f;
    uint16 offset;
    uint32 mask;

    /* LOOP-01: uint8 counter can never reach 300, loop never ends. */
    for (step = 0u; step < 300u; step++)
    {
        s_filter[step % FILTER_DEPTH] = s_calibration;
    }

    /* LOOP-06: floating-point loop counter. */
    for (f = 0.0f; f < 1.0f; f += 0.1f)
    {
        s_filter[0] = (uint16)(f * 10.0f);
    }

    /* MEM-07: offset read before it is written. */
    s_filter[1] = offset;

    /* INT-02: shift by the full width of the type. */
    mask = 1u << 32;
    s_filter[2] = (uint16)mask;

    /* INT-01: constant does not fit in uint8. */
    step = 300;
    (void)step;
}

void Sensor_MainFunction(void)
{
    uint16 speed = 0u;

    if (CanRx_GetSpeed(&speed) == E_OK)
    {
        g_vehicleSpeed = CLAMP(speed, 0u, 300u);
    }
    s_samples[3] = Sensor_Average(s_samples, (uint8)SENSOR_COUNT);
    s_samples[4] = (uint16)(s_samples[4] * s_gain[4]);
    /* MEM-01: constant index 10 on a 10-element array. */
    s_samples[SENSOR_COUNT] = Sensor_Scale(s_samples[0], 4u);
    Sensor_Calibrate();
}
