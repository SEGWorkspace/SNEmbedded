#include "gateway.h"

int main(void)
{
    for (;;)
    {
        CanGw_MainFunction();
        Brake_MainFunction();
        Infotain_MainFunction();
    }
}
