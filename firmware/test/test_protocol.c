/* Checks the C encoder against the Python-generated vectors, byte for byte.
 * Build & run:  make -C firmware/test   (needs gcc + OpenSSL dev headers) */
#include <stdio.h>
#include <openssl/hmac.h>
#include <openssl/evp.h>
#include "../include/resqbox_protocol.h"
#include "test_vectors.h"

void rq_hmac_sha256(const uint8_t *key, size_t key_len, const uint8_t *msg, size_t msg_len, uint8_t out[32]) {
    unsigned int n = 32;
    HMAC(EVP_sha256(), key, (int)key_len, msg, msg_len, out, &n);
}

static int fails = 0;
static void check(const char *name, const uint8_t *got, const uint8_t *want, size_t n) {
    if (memcmp(got, want, n) == 0) { printf("  ok    %s (%zu bytes)\n", name, n); return; }
    fails++;
    printf("  FAIL  %s\n    got  ", name);
    for (size_t i = 0; i < n; i++) printf("%02x", got[i]);
    printf("\n    want ");
    for (size_t i = 0; i < n; i++) printf("%02x", want[i]);
    printf("\n");
}

int main(void) {
    uint8_t b[64];
    printf("resQbox C encoder vs Python test vectors\n");
    rq_encode_alert(b, TV_KEY, 32, 0xB0C5A001, 0x1234, 1797300000, 112612000, 783221000, RQ_F_IMPACT | RQ_F_SUDDEN_STOP, 0, 0);
    check("alert_basic", b, TV_ALERT_BASIC, RQ_ALERT_LEN);
    rq_encode_alert(b, TV_KEY, 32, 1, 0xFFFF, 1797300123, -338688197, -1512092955, RQ_F_IMPACT | RQ_F_ROLLOVER | RQ_F_GPS_STALE, 7, 7);
    check("alert_retry_southwest", b, TV_ALERT_RETRY_SOUTHWEST, RQ_ALERT_LEN);
    rq_encode_alert(b, TV_KEY, 32, 0xDEADBEEF, 1, 0, 0, 0, RQ_F_MANUAL_SOS, 0, 0);
    check("alert_sos", b, TV_ALERT_SOS, RQ_ALERT_LEN);
    rq_encode_report(b, TV_KEY, 32, 0xB0C5A001, 0x1234, 1797300001, 918, 600, 4, RQ_V_CAR, 2, 0, 99, 0, 980, 0, 0);
    check("report_car", b, TV_REPORT_CAR, RQ_REPORT_LEN);
    rq_encode_report(b, TV_KEY, 32, 0xB0C5A002, 42, 1797300002, 1450, 723, 170, RQ_V_TRUCK, 1, 1, 41, 2, 1570, 3, 3);
    check("report_truck_hazmat", b, TV_REPORT_TRUCK_HAZMAT, RQ_REPORT_LEN);
    rq_encode_ack(b, TV_KEY, 32, 0xB0C5A001, 0x1234, 1797300040, RQ_ACK_DISPATCHED, 15, 0);
    check("ack_dispatched", b, TV_ACK_DISPATCHED, RQ_ACK_LEN);
    rq_encode_ack(b, TV_KEY, 32, 0x56000101, 0x1234, 1797300030, RQ_ACK_VOLUNTEER_ACCEPTED, 0, 0xB0C5A001);
    check("ack_volunteer", b, TV_ACK_VOLUNTEER, RQ_ACK_LEN);

    /* tamper check: flip one bit, verify must fail */
    memcpy(b, TV_ALERT_BASIC, RQ_ALERT_LEN);
    int ok_before = rq_verify(TV_KEY, 32, b, RQ_ALERT_LEN);
    b[12] ^= 0x01;
    int ok_after = rq_verify(TV_KEY, 32, b, RQ_ALERT_LEN);
    if (ok_before && !ok_after) printf("  ok    tampered packet rejected\n"); else { fails++; printf("  FAIL  tamper check\n"); }

    printf(fails ? "%d FAILED\n" : "all passed\n", fails);
    return fails != 0;
}
