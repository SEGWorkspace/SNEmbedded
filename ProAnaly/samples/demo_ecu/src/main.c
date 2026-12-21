#include "Std_Types.h"
#include "can_rx.h"
#include "sensor.h"
#include "diag.h"

#define TASK_PERIOD_MS  10u

static uint32 s_tickCount = 0u;
uint32 g_uptimeMs;                       /* written only here: could be static */
const uint8 k_swVersion[4] = { 1u, 4u, 2u, 0u };

static void Scheduler_Tick(void)
{
    s_tickCount++;
    g_uptimeMs += TASK_PERIOD_MS;
}

int main(void)
{
    Sensor_Init();
    Diag_Init();

    for (;;)
    {
        Scheduler_Tick();
        CanRx_MainFunction();
        Sensor_MainFunction();
        Diag_MainFunction();
    }
}
