/* Host test of the key store CPS commands (crypto/ks_cps.h, 0xC0..0xC4), run through the real hook and
 * key store on a RAM-backed fake SPI flash. Requests are built byte by byte here from the documented
 * layout, not from the firmware's own structs.
 * Build: see tests/run_all.sh (needs $HOOK and ks_cps.c). */
#include <stdio.h>
#include <string.h>
#include "crypto/dmr_aes.h"
#include "crypto/dmr_aes_hook.h"
#include "crypto/dmr_ep.h"
#include "crypto/dmr_tyt_ep.h"
#include "crypto/keystore.h"
#include "crypto/ks_cps.h"
#include "functions/codeplug.h"
#include "functions/ticks.h"
#include "hardware/SPI_Flash.h"

#define FLASH_SZ 0x100000
static uint8_t s_flash[FLASH_SZ];
static int s_failWrites;
bool SPI_Flash_read(uint32_t a, uint8_t *b, int n) { if (a + (uint32_t)n > FLASH_SZ) return false; memcpy(b, s_flash + a, (size_t)n); return true; }
bool SPI_Flash_write(uint32_t a, uint8_t *b, int n) { if (s_failWrites || a + (uint32_t)n > FLASH_SZ) return false; memcpy(s_flash + a, b, (size_t)n); return true; }
bool codeplugGetOpenGD77CustomDataBounded(CodeplugCustomDataType_t t, uint8_t *b, int n) { (void)t; (void)b; (void)n; return false; }
bool codeplugSetOpenGD77CustomData(CodeplugCustomDataType_t t, uint8_t *b, int n) { (void)t; (void)b; (void)n; return true; }
uint32_t ticksGetMillis(void) { static uint32_t t = 0; return t += 60; }

static int fails;
#define CHECK(c, m) do { if (!(c)) { printf("  FAIL: %s\n", m); fails++; } } while (0)

static uint8_t req[2048], rep[2048];

static unsigned ref16(const uint8_t *p, int n)
{
    unsigned long c = 0xFFFFFFFFul;
    for (int i = 0; i < n; i++) { c ^= p[i]; for (int b = 0; b < 8; b++) c = (c & 1) ? (c >> 1) ^ 0xEDB88320ul : c >> 1; }
    return (unsigned)((~c) & 0xFFFF);
}

/* PUT builder */
static int s_n;
static void putBegin(uint8_t tx) { memset(req, 0, sizeof req); req[0] = 'C'; req[1] = 0xC2; req[3] = tx; s_n = 0; }
static void putEntry(uint8_t rec, uint8_t kind, uint8_t keyId, const char *name, const uint8_t *key, uint8_t len)
{
    uint8_t *e = req + 4 + 48 * s_n++;
    e[0] = rec; e[1] = kind; e[2] = keyId; e[3] = 0; e[4] = len;
    if (name) { strncpy((char *)e + 5, name, 11); }
    if (key)  { memcpy(e + 16, key, len); }
    req[2] = (uint8_t)s_n;
}
static int put(void) { int n = ksCpsCommand(req, rep, sizeof rep); return (n == 3 && rep[0] == 0xC2) ? rep[1] : -1; }

static int info(void)
{
    memset(req, 0, sizeof req); req[0] = 'C'; req[1] = 0xC0;
    return ksCpsCommand(req, rep, sizeof rep);
}
static const uint8_t *listOne(uint8_t rec)
{
    memset(req, 0, sizeof req); req[0] = 'C'; req[1] = 0xC1; req[2] = rec; req[3] = 1;
    int n = ksCpsCommand(req, rep, sizeof rep);
    return (n == 2 + 18 && rep[1] == 1) ? rep + 2 : NULL;
}

int main(void)
{
    uint8_t aes[32], ep[5] = { 1, 2, 3, 4, 5 }, tyt[16], bp[2] = { 0x12, 0x34 };
    const uint8_t *l;
    for (int i = 0; i < 32; i++) aes[i] = (uint8_t)(0x80 + i);
    for (int i = 0; i < 16; i++) tyt[i] = (uint8_t)(0x30 + i);
    memset(s_flash, 0xFF, sizeof s_flash);
    dmrAesInit();
    printf("key store CPS commands\n");

    /* request length for the multi-packet PUT */
    putBegin(0xFF); putEntry(1, 1, 0, NULL, aes, 32); putEntry(2, 1, 0, NULL, aes, 32);
    CHECK(ksCpsRequestLength(req, 64) == 4 + 2 * 48, "PUT length from its count");
    req[2] = 41; CHECK(ksCpsRequestLength(req, 64) == 0, "PUT of 41 records has no length (refused)");
    req[1] = 0xC0; CHECK(ksCpsRequestLength(req, 64) == 0, "INFO fits one packet");

    /* INFO on a fresh radio */
    CHECK(info() == 8 && rep[0] == 0xC0 && rep[1] == KS_CPS_VERSION && rep[2] == KS_INIT_EMPTY && rep[3] == 64 &&
          rep[4] == 0 && rep[5] == 0 && rep[6] == 11, "INFO on an empty store");

    /* one PUT: four kinds, custom IDs and names, TX record set, all in one write */
    putBegin(40);
    putEntry(1,  KS_KIND_AES256, 200, "Fire",   aes, 32);
    putEntry(40, KS_KIND_ARC4,   7,   "XPR",    ep,  5);
    putEntry(41, KS_KIND_TYT_EP, 0xF1, "TYT",   tyt, 16);
    putEntry(64, KS_KIND_TYT_BP, 0,   "Scram12345678", bp, 2);   /* name cut to 11 */
    CHECK(put() == KS_CPS_OK, "PUT four records");
    CHECK(info() == 8 && rep[2] == KS_INIT_LOADED && rep[4] == 40 && rep[5] == 4, "INFO: loaded, TX 40, 4 used");
    CHECK(dmrAesTxKeyId() == 40, "RAM TX record follows");
    CHECK(dmr_keys_find(DMR_ALG_AES256, 200) == 1 && dmr_keys_find(DMR_EP_ALG_ID, 7) == 40, "RAM table reloaded: RX finds by ID");
    CHECK(dmrAesSlotAlg(41) == DMR_ALG_TYT_EP && dmr_keys_tyt_mask(41) != NULL, "TYT EP mask computed on load");

    l = listOne(1);
    CHECK(l && l[0] == 1 && l[1] == KS_KIND_AES256 && l[2] == 200 && l[4] == 32 && memcmp(l + 5, "Fire", 5) == 0 &&
          (unsigned)(l[16] << 8 | l[17]) == ref16(aes, 32), "LIST record 1: kind, ID, name, check");
    l = listOne(64);
    CHECK(l && l[1] == KS_KIND_TYT_BP && memcmp(l + 5, "Scram123456", 11) == 0 && (unsigned)(l[16] << 8 | l[17]) == ref16(bp, 2),
          "LIST record 64: BP, name cut to 11");
    l = listOne(2);
    CHECK(l && l[0] == 2 && l[1] == 0 && l[16] == 0 && l[17] == 0, "LIST empty record");

    /* LIST everything in one reply */
    memset(req, 0, sizeof req); req[0] = 'C'; req[1] = 0xC1; req[2] = 1; req[3] = 64;
    CHECK(ksCpsCommand(req, rep, sizeof rep) == 2 + 64 * 18 && rep[1] == 64 && rep[2 + 63 * 18] == 64, "LIST all 64");
    CHECK(ksCpsCommand(req, rep, 2 + 10 * 18) == 2 + 10 * 18 && rep[1] == 10, "LIST stops at the reply buffer");

    /* READKEY */
    memset(req, 0, sizeof req); req[0] = 'C'; req[1] = 0xC3; req[2] = 40;
    CHECK(ksCpsCommand(req, rep, sizeof rep) == 35 && rep[1] == KS_KIND_ARC4 && rep[2] == 5 && memcmp(rep + 3, ep, 5) == 0,
          "READKEY returns the ARC4 key");

    /* keep-key edit: new ID and name, the key stays */
    putBegin(0xFF); putEntry(1, KS_KIND_AES256, 9, "Ops", NULL, 0);
    CHECK(put() == KS_CPS_OK, "rename + new ID without the key");
    l = listOne(1);
    CHECK(l && l[2] == 9 && memcmp(l + 5, "Ops", 4) == 0 && (unsigned)(l[16] << 8 | l[17]) == ref16(aes, 32), "key kept, ID 9, name Ops");
    CHECK(dmr_keys_find(DMR_ALG_AES256, 9) == 1 && dmr_keys_find(DMR_ALG_AES256, 200) == 0, "RX uses the new ID");

    /* refusals: nothing is written */
    {
        int f0 = fails;
        uint32_t before = 0; for (int i = 0; i < 8192; i++) before = before * 31 + s_flash[KS_FLASH_BASE + i];
        uint8_t zero[2] = { 0, 0 };
        putBegin(0xFF); putEntry(3, KS_KIND_AES256, 3, "a", aes, 32); putEntry(0, KS_KIND_AES256, 3, "b", aes, 32);
        CHECK(put() == KS_CPS_BAD_RECORD && rep[2] == 1, "record 0 refused, index 1");
        putBegin(0xFF); putEntry(3, KS_KIND_AES256, 3, "a", aes, 32); putEntry(3, KS_KIND_ARC4, 3, "b", ep, 5);
        CHECK(put() == KS_CPS_BAD_RECORD && rep[2] == 1, "same record twice refused");
        putBegin(0xFF); putEntry(3, KS_KIND_AES128, 3, "a", aes, 16);
        CHECK(put() == KS_CPS_BAD_KIND, "reserved kind refused");
        putBegin(0xFF); putEntry(3, KS_KIND_AES256, 3, "a", aes, 16);
        CHECK(put() == KS_CPS_BAD_LEN, "wrong length refused");
        putBegin(0xFF); putEntry(3, KS_KIND_AES256, 3, "a", NULL, 0);
        CHECK(put() == KS_CPS_NOTHING_TO_KEEP, "keep-key on an empty record refused");
        putBegin(0xFF); putEntry(40, KS_KIND_AES256, 3, "a", NULL, 0);
        CHECK(put() == KS_CPS_NOTHING_TO_KEEP, "keep-key with a different kind refused");
        putBegin(0xFF); putEntry(3, KS_KIND_TYT_BP, 0, "a", zero, 2);
        CHECK(put() == KS_CPS_WEAK_KEY, "BP 0000 refused");
        putBegin(5); putEntry(3, KS_KIND_AES256, 3, "a", aes, 32);
        CHECK(put() == KS_CPS_BAD_TX && rep[2] == 0xFF, "TX on an empty record refused");
        putBegin(65); putEntry(3, KS_KIND_AES256, 3, "a", aes, 32);
        CHECK(put() == KS_CPS_BAD_TX, "TX 65 refused");
        putBegin(0xFF); req[2] = 0;
        CHECK(put() == KS_CPS_BAD_REQUEST, "PUT of 0 records that sets no TX refused");
        putBegin(5); req[2] = 0;
        CHECK(put() == KS_CPS_BAD_TX, "TX-only PUT on an empty record refused");
        uint32_t after = 0; for (int i = 0; i < 8192; i++) after = after * 31 + s_flash[KS_FLASH_BASE + i];
        CHECK(before == after, "refused PUTs wrote nothing");
        printf("  %s refusals\n", fails == f0 ? "PASS" : "FAIL");
    }

    /* a failed flash write is reported and changes nothing */
    s_failWrites = 1;
    putBegin(0xFF); putEntry(2, KS_KIND_AES256, 2, "x", aes, 32);
    CHECK(put() == KS_CPS_WRITE_FAILED, "failed write reported");
    s_failWrites = 0;
    CHECK(dmrAesSlotAlg(2) == 0 && listOne(1)[2] == 9, "store unchanged after a failed write");

    /* emptying the TX record turns encrypted TX off; emptying plus TX elsewhere in one batch works */
    putBegin(0xFF); putEntry(40, KS_KIND_NONE, 0, NULL, NULL, 0);
    CHECK(put() == KS_CPS_OK && dmrAesTxKeyId() == 0 && dmrAesSlotAlg(40) == 0, "emptying the TX record: TX off");
    putBegin(1); putEntry(41, KS_KIND_NONE, 0, NULL, NULL, 0);
    CHECK(put() == KS_CPS_OK && dmrAesTxKeyId() == 1 && dmrAesSlotAlg(41) == 0, "delete + TX select in one write");

    /* TX-only PUT (no records) */
    putBegin(64); req[2] = 0;
    CHECK(put() == KS_CPS_OK && dmrAesTxKeyId() == 64, "TX-only PUT selects record 64");
    putBegin(0); req[2] = 0;
    CHECK(put() == KS_CPS_OK && dmrAesTxKeyId() == 0, "TX-only PUT turns TX off");
    putBegin(1); req[2] = 0;
    CHECK(put() == KS_CPS_OK && dmrAesTxKeyId() == 1, "TX back to record 1");

    /* survives a reboot */
    dmrAesInit(); dmrAesLoadKeys();
    CHECK(dmrAesTxKeyId() == 1 && dmr_keys_find(DMR_ALG_AES256, 9) == 1 && dmrAesSlotAlg(64) == DMR_TYT_BP_ALG_ID, "after reboot");

    /* a full batch of 40 */
    putBegin(0xFF);
    for (int r = 2; r < 42; r++) { putEntry((uint8_t)r, KS_KIND_ARC4, (uint8_t)r, "bulk", ep, 5); }
    CHECK(put() == KS_CPS_OK && info() == 8 && rep[5] == 42, "PUT of 40 records in one write");

    /* WIPE */
    memset(req, 0, sizeof req); req[0] = 'C'; req[1] = 0xC4; memcpy(req + 2, "WIPX", 4);
    CHECK(ksCpsCommand(req, rep, sizeof rep) == 2 && rep[1] == KS_CPS_BAD_REQUEST && dmrAesSlotAlg(1) != 0, "WIPE needs its magic");
    memcpy(req + 2, "WIPE", 4);
    CHECK(ksCpsCommand(req, rep, sizeof rep) == 2 && rep[1] == KS_CPS_OK, "WIPE");
    CHECK(dmrAesSlotAlg(1) == 0 && dmrAesTxKeyId() == 0 && info() == 8 && rep[5] == 0 && rep[2] == KS_INIT_EMPTY, "wiped: nothing left");

    /* not ours */
    memset(req, 0, sizeof req); req[0] = 'C'; req[1] = 0x80;
    CHECK(ksCpsCommand(req, rep, sizeof rep) == 0, "other commands are not handled here");

    if (fails) { printf("%d FAILURE(S)\n", fails); return 1; }
    printf("ALL PASS\n");
    return 0;
}
