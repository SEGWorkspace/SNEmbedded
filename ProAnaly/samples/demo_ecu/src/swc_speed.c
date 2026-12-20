/* SpeedMonitor software component: runnables called by the RTE (see config/SpeedMonitor.arxml). */
#include "Rte_SpeedMonitor.h"

#define SPEED_LIMIT_KMH  130u

static uint16 s_speed;

void SpeedMonitor_Run10ms(void)
{
    uint8 level = 0u;
    if (Rte_Read_VehicleSpeed_Speed(&s_speed) == E_OK)
    {
        if (s_speed > SPEED_LIMIT_KMH)
        {
            level = 2u;
        }
        (void)Rte_Write_SpeedWarning_Level(level);
    }
    /* ARX-01: ARXML says SpeedStatus.Flags is uint8, the code sends 4 bytes. */
    (void)Rte_Write_SpeedStatus_Flags(0x01u);
    /* ARX-02: VehicleSpeed is a required (R) port, so the component must not write it. */
    (void)Rte_Write_VehicleSpeed_Speed(s_speed);
}
