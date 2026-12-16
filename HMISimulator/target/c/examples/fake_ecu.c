/*
 * fake_ecu - a stand-in for the target HMI application, written in C so it runs on the real
 * target hardware (or any PC) for sim-to-sim and link tests.
 *
 * It receives the HMI PDUs (SoAd over UDP), reacts like a simple HMI would, and answers with
 * TGT_DisplayStatus and TGT_Warnings every 100 ms (with an alive counter):
 *   Vol +/- change the volume (ignition ACC/ON), Mute sets it to 0, Menu opens Settings,
 *   Home/Back go Home, reverse gear opens the camera, speed and gear are mirrored, seatbelt
 *   chime above 10 km/h, door-open warning, low-battery warning below 15 %, parked-only
 *   lock above 5 km/h, touch presses are counted.
 *
 *   hmi_fake_ecu [--port 50000] [--reply 127.0.0.1:50001]
 * Without --reply it answers to the address the HMI PDUs come from, on port 50001.
 */
#include <stdio.h>
#include <string.h>

#include "hmi_db.h"
#include "hmi_target.h"
#include "hmi_udp.h"

#define PDU(name) (&hmi_db_pdus[HMI_PDU_##name##_IDX])

static uint8_t rx[HMI_DB_PDU_COUNT][64];
static uint8_t prev_swc[HMI_PDU_HMI_STEERINGWHEEL_LEN];
static double prev_gear = -1;
static uint8_t status_buf[HMI_PDU_TGT_DISPLAYSTATUS_LEN];
static uint8_t warn_buf[HMI_PDU_TGT_WARNINGS_LEN];

static double get(size_t pdu_idx, uint16_t sig) { return hmi_get(&hmi_db_pdus[pdu_idx], rx[pdu_idx], sig); }

static int rising(uint16_t sig) {
    const hmi_pdu_def_t *p = PDU(HMI_STEERINGWHEEL);
    return hmi_get(p, rx[HMI_PDU_HMI_STEERINGWHEEL_IDX], sig) != 0 && hmi_get(p, prev_swc, sig) == 0;
}

static void react(void) {
    const hmi_pdu_def_t *st = PDU(TGT_DISPLAYSTATUS), *wn = PDU(TGT_WARNINGS);
    double speed = get(HMI_PDU_VEH_POWERTRAIN_IDX, HMI_SIG_VEHICLESPEED);
    double gear = get(HMI_PDU_VEH_POWERTRAIN_IDX, HMI_SIG_GEARPOSITION);
    double ign = get(HMI_PDU_VEH_BODY_IDX, HMI_SIG_IGNITION);
    double vol = hmi_get(st, status_buf, HMI_SIG_TGT_VOLUME);
    int any_door;
    if (ign == HMI_IGNITION_ACC || ign == HMI_IGNITION_ON) {
        if (rising(HMI_SIG_SWC_VOLUMEUP)) vol += 1;
        if (rising(HMI_SIG_SWC_VOLUMEDOWN)) vol -= 1;
    }
    if (rising(HMI_SIG_SWC_MUTE)) vol = 0;
    hmi_set(st, status_buf, HMI_SIG_TGT_VOLUME, vol);
    if (rising(HMI_SIG_SWC_MENU)) hmi_set(st, status_buf, HMI_SIG_TGT_ACTIVESCREEN, HMI_TGT_ACTIVESCREEN_SETTINGS);
    if (rising(HMI_SIG_SWC_HOME) || rising(HMI_SIG_SWC_BACK))
        hmi_set(st, status_buf, HMI_SIG_TGT_ACTIVESCREEN, HMI_TGT_ACTIVESCREEN_HOME);
    if (rising(HMI_SIG_SWC_PHONE)) hmi_set(st, status_buf, HMI_SIG_TGT_ACTIVESCREEN, HMI_TGT_ACTIVESCREEN_PHONE);
    if (gear == HMI_GEARPOSITION_R && prev_gear != HMI_GEARPOSITION_R)   /* on the shift into reverse */
        hmi_set(st, status_buf, HMI_SIG_TGT_ACTIVESCREEN, HMI_TGT_ACTIVESCREEN_CAMERA);
    prev_gear = gear;
    hmi_set(st, status_buf, HMI_SIG_TGT_DISPLAYEDSPEED, speed);
    hmi_set(st, status_buf, HMI_SIG_TGT_DISPLAYEDGEAR, gear);
    hmi_set(st, status_buf, HMI_SIG_TGT_ROTARYFOCUS, get(HMI_PDU_HMI_ROTARYKNOB_IDX, HMI_SIG_ROTARY_POSITION));
    hmi_set(st, status_buf, HMI_SIG_TGT_THEME, get(HMI_PDU_HMI_PROFILE_IDX, HMI_SIG_THEMEREQUEST));

    hmi_set(wn, warn_buf, HMI_SIG_TGT_SEATBELTCHIME,
            get(HMI_PDU_VEH_BODY_IDX, HMI_SIG_SEATBELTDRIVER) == HMI_SEATBELTDRIVER_UNFASTENED && speed > 10);
    any_door = get(HMI_PDU_VEH_BODY_IDX, HMI_SIG_DOORFL) || get(HMI_PDU_VEH_BODY_IDX, HMI_SIG_DOORFR) ||
               get(HMI_PDU_VEH_BODY_IDX, HMI_SIG_DOORRL) || get(HMI_PDU_VEH_BODY_IDX, HMI_SIG_DOORRR) ||
               get(HMI_PDU_VEH_BODY_IDX, HMI_SIG_TRUNK) || get(HMI_PDU_VEH_BODY_IDX, HMI_SIG_HOOD);
    hmi_set(wn, warn_buf, HMI_SIG_TGT_DOOROPENWARNING, any_door);
    hmi_set(wn, warn_buf, HMI_SIG_TGT_LOWBATTERYWARNING, get(HMI_PDU_VEH_BATTERY_IDX, HMI_SIG_BATTERYSOC) < 15);
    hmi_set(wn, warn_buf, HMI_SIG_TGT_PARKEDONLYLOCK, speed > 5);
    hmi_set(wn, warn_buf, HMI_SIG_TGT_AEBDISPLAYED, get(HMI_PDU_ADAS_STATUS_IDX, HMI_SIG_AEBWARNING));
    memcpy(prev_swc, rx[HMI_PDU_HMI_STEERINGWHEEL_IDX], sizeof prev_swc);
}

int main(int argc, char **argv) {
    uint16_t port = 50000;
    struct sockaddr_in reply;
    int have_reply = 0, i;
    uint8_t buf[65536], out[256];
    uint64_t next_tx = 0;
    uint32_t alive = 0;
    double last_touch = 0;
    hmi_sock_t s;
    for (i = 1; i < argc; ++i) {
        if (!strcmp(argv[i], "--port") && i + 1 < argc) port = (uint16_t)atoi(argv[++i]);
        else if (!strcmp(argv[i], "--reply") && i + 1 < argc) {
            if (!hmi_parse_addr(argv[++i], &reply)) { fprintf(stderr, "bad --reply address\n"); return 2; }
            have_reply = 1;
        } else {
            printf("usage: %s [--port 50000] [--reply host:port]\n", argv[0]);
            return 2;
        }
    }
    for (i = 0; i < (int)HMI_DB_PDU_COUNT; ++i) hmi_pdu_init(&hmi_db_pdus[i], rx[i]);
    hmi_pdu_init(PDU(TGT_DISPLAYSTATUS), status_buf);
    hmi_pdu_init(PDU(TGT_WARNINGS), warn_buf);
    memcpy(prev_swc, rx[HMI_PDU_HMI_STEERINGWHEEL_IDX], sizeof prev_swc);
    s = hmi_udp_open(port, NULL);
    if (s == HMI_BAD_SOCK) { fprintf(stderr, "cannot open UDP port %u\n", port); return 1; }
    printf("hmi_fake_ecu: listening on UDP %u, answering every 100 ms\n", port);
    fflush(stdout);
    for (;;) {
        struct sockaddr_in from;
        int n = hmi_udp_recv(s, buf, sizeof buf, &from, 10);
        uint64_t now = hmi_now_ms();
        if (n > 0) {
            size_t off = 0;
            hmi_frame_t f;
            while (hmi_soad_next(buf, (size_t)n, &off, &f) == 1) {
                const hmi_pdu_def_t *p = hmi_find_pdu(hmi_db_pdus, HMI_DB_PDU_COUNT, f.id);
                size_t idx;
                if (!p || p->direction != HMI_DIR_TX) continue;
                idx = (size_t)(p - hmi_db_pdus);
                memcpy(rx[idx], f.payload, f.length < 64 ? f.length : 64);
                if (idx == HMI_PDU_HMI_TOUCH_IDX) {
                    double ts = hmi_get(p, rx[idx], HMI_SIG_TOUCH_STATE);
                    if (ts == HMI_TOUCH_STATE_PRESSED && last_touch != HMI_TOUCH_STATE_PRESSED)
                        hmi_set(PDU(TGT_WARNINGS), warn_buf, HMI_SIG_TGT_TOUCHACK,
                                hmi_get(PDU(TGT_WARNINGS), warn_buf, HMI_SIG_TGT_TOUCHACK) + 1);
                    last_touch = ts;
                }
                react();
            }
            if (!have_reply) {
                reply = from;
                reply.sin_port = htons(50001);
                have_reply = 1;
                printf("answering to %s:50001\n", inet_ntoa(from.sin_addr));
                fflush(stdout);
            }
        }
        if (have_reply && now >= next_tx) {
            size_t len = 0;
            next_tx = now + 100;
            hmi_e2e_protect(PDU(TGT_DISPLAYSTATUS), status_buf, alive++);
            len += hmi_soad_pack(out + len, sizeof out - len, HMI_PDU_TGT_DISPLAYSTATUS_ID, status_buf, sizeof status_buf);
            len += hmi_soad_pack(out + len, sizeof out - len, HMI_PDU_TGT_WARNINGS_ID, warn_buf, sizeof warn_buf);
            hmi_udp_send(s, out, len, &reply);
        }
    }
}
