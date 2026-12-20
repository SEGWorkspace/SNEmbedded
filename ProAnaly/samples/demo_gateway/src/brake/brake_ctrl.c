/* Brake controller (ASIL D). */
#include "gateway.h"
#include "Det.h"
#include "Com.h"

typedef struct
{
    volatile uint32 MODER;
    volatile uint32 OTYPER;
    volatile uint32 OSPEEDR;
    volatile uint32 PUPDR;
    volatile uint32 IDR;
    volatile uint32 ODR;
    volatile uint32 BSRR;
} GPIO_Type;

#define GPIOA  ((GPIO_Type *)0x48000000u)

uint16 g_brakeTorque;
static uint8 s_mode;

/* @req SWR-BRK-001 Check the brake inputs */
Std_ReturnType Brake_Check(void)
{
    if (s_mode > 3u)
    {
        /* ERR-03: an error is returned but never reported to DET or DEM. */
        return E_NOT_OK;
    }
    return E_OK;
}

/* @req SWR-BRK-002 */
Std_ReturnType Brake_SetMode(uint8 mode)
{
    if (mode > 3u)
    {
        (void)Det_ReportError(20u, 0u, 1u, 2u);
        return E_NOT_OK;
    }
    s_mode = mode;
    return E_OK;
}

/* @req SWR-BRK-003 Brake main function */
void Brake_MainFunction(void)
{
    Std_ReturnType ret;
    ret = Brake_Check();                 /* ERR-02: stored but never checked */
    Brake_SetMode(2u);                   /* ERR-01: error result ignored */
    g_brakeTorque = (uint16)(GPIOA->IDR & 0xFFFFu);
    GPIOA->IDR = 1u;                     /* SVD-01: IDR is read-only */
    GPIOA->ODR = 1u;
    GPIOA->BSRR |= 0x1u;                 /* SVD-02: BSRR is write-only, |= reads it */
    (void)Com_SendSignal(ComConf_ComSignal_BrakeTorque, &g_brakeTorque); /* CAN-02: signal is signed */
    *(volatile uint32 *)0x48000040u = 0u; /* SVD-03: no register at this address */
    Infotain_Log(g_brakeTorque);         /* FFI-02: ASIL D code calls QM code */
    return;
    g_brakeTorque = 0u;                  /* STR-07: unreachable */
}

/* TRC-01: ASIL D function with no requirement id. */
uint16 Brake_GetTorque(void)
{
    return g_brakeTorque;
}
