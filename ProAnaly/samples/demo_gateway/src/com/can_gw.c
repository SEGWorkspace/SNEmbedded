/* CAN gateway (ASIL B). Frames arrive from CanIf through the RxIndication callback. */
#include <string.h>
#include "gateway.h"
#include "Com.h"
#include "Det.h"

#define GW_BUF_LEN    8u
#define GW_TABLE_LEN  16u

static uint8 s_rxBuf[GW_BUF_LEN];
static uint8 s_routeCount[GW_TABLE_LEN];
static uint8 s_lastLen;

/* @req SWR-GW-001 Route received frames */
void CanGw_RxIndication(PduIdType PduId, const PduInfoType *PduInfoPtr)
{
    uint8 route;
    uint8 i;
    PduLengthType len = PduInfoPtr->SduLength;

    (void)PduId;
    /* SEC-02: length comes from the bus and is not checked against GW_BUF_LEN. */
    memcpy(s_rxBuf, PduInfoPtr->SduDataPtr, len);

    /* SEC-01: the first payload byte is used as an index without a range check. */
    route = PduInfoPtr->SduDataPtr[0];
    s_routeCount[route]++;

    /* SEC-03: loop bound taken from the frame. */
    for (i = 0u; i < PduInfoPtr->SduDataPtr[1]; i++)
    {
        s_rxBuf[i] = 0u;
    }
    s_lastLen = (uint8)len;
}

/* @req SWR-GW-002 Checked copy: no finding expected */
void CanGw_RxIndicationChecked(PduIdType PduId, const PduInfoType *PduInfoPtr)
{
    uint8 route;
    (void)PduId;
    if (PduInfoPtr->SduLength <= GW_BUF_LEN)
    {
        memcpy(s_rxBuf, PduInfoPtr->SduDataPtr, PduInfoPtr->SduLength);
    }
    route = PduInfoPtr->SduDataPtr[0];
    if (route < GW_TABLE_LEN)
    {
        s_routeCount[route]++;
    }
}

/* @req SWR-GW-003 */
void CanGw_MainFunction(void)
{
    uint8 speed;
    /* CAN-01: VehicleSpeed is a 16-bit signal in the DBC, received into an 8-bit variable. */
    (void)Com_ReceiveSignal(ComConf_ComSignal_VehicleSpeed, &speed);
    Infotain_Log(speed);
    (void)s_lastLen;
}

/* RNG-01: the value range analysis follows both calls into CanGw_CountRoute(): 20 is out of range. */
static void CanGw_CountRoute(uint8 r)
{
    s_routeCount[r]++;
}

void CanGw_Routes(void)
{
    CanGw_CountRoute(3u);
    CanGw_CountRoute(GW_TABLE_LEN + 4u);
    s_routeCount[(s_lastLen % GW_TABLE_LEN)]++;     /* proven safe: 0..15 */
}
