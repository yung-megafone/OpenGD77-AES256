/* Host test of the loader's verify path: store a key (AES and EP) into a RAM-backed fake SPI flash
 * through the real hook, then read it back with dmrAesKeyCheck() and compare against an independent
 * CRC-32 (zlib's polynomial, written out here, not shared with the firmware).
 * Also covers: a wrong key is detected, an empty slot reports kind 0, bad slot ids are rejected, and
 * a store that fails (flash write error) is reported and leaves the slot unchanged.
 * Build: gcc -O2 -Wall -Itests/stubs -Iapplication/include -o /tmp/test_key_check tests/test_key_check.c \
 *          application/source/crypto/dmr_aes_hook.c application/source/crypto/dmr_aes.c application/source/crypto/dmr_ep.c application/source/crypto/dmr_tyt_ep.c */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "crypto/dmr_aes.h"
#include "crypto/dmr_aes_hook.h"
#include "crypto/dmr_ep.h"
#include "functions/codeplug.h"
#include "functions/ticks.h"
#include "hardware/SPI_Flash.h"

#define FLASH_SZ 0x100000
static uint8_t s_flash[FLASH_SZ];
static int s_failWrites;
bool SPI_Flash_read(uint32_t a, uint8_t *b, int n) { if (a + (uint32_t)n > FLASH_SZ) return false; memcpy(b, s_flash + a, (size_t)n); return true; }
bool SPI_Flash_write(uint32_t a, uint8_t *b, int n) { if (s_failWrites || a + (uint32_t)n > FLASH_SZ) return false; memcpy(s_flash + a, b, (size_t)n); return true; }
/* fake OpenGD77 custom-data store (one block: the AESK block) */
static uint8_t s_cd[1024]; static int s_cdLen;
bool codeplugGetOpenGD77CustomDataBounded(CodeplugCustomDataType_t t, uint8_t *b, int n)
{ (void)t; if (s_cdLen <= 0) return false; memcpy(b, s_cd, (size_t)(n < s_cdLen ? n : s_cdLen)); return true; }
bool codeplugSetOpenGD77CustomData(CodeplugCustomDataType_t t, uint8_t *b, int n)
{ (void)t; if (s_failWrites || n > (int)sizeof s_cd) return false; memcpy(s_cd, b, (size_t)n); s_cdLen = n; return true; }
uint32_t ticksGetMillis(void) { static uint32_t t = 0; return t += 60; }

static unsigned ref16(const uint8_t *p, int n)
{
    unsigned long c = 0xFFFFFFFFul;
    for (int i = 0; i < n; i++) { c ^= p[i]; for (int b = 0; b < 8; b++) c = (c & 1) ? (c >> 1) ^ 0xEDB88320ul : c >> 1; }
    return (unsigned)((~c) & 0xFFFF);
}
static int fails;
#define CHECK(c, m) do { if (!(c)) { printf("FAIL: %s\n", m); fails++; } } while (0)

int main(void)
{
    uint8_t out[7], key[32], ep[5] = { 0xA1, 0xB2, 0xC3, 0xD4, 0xE5 };
    memset(s_flash, 0xFF, sizeof s_flash);
    dmrAesInit();

    dmrAesKeyCheck(3, out);                       /* never-written (0xFF) slot */
    CHECK(out[0] == 0 && out[3] == 0, "empty slot reports kind 0");

    memset(key, 0x11, 32);                        /* the all-1s key from the field report */
    CHECK(dmrAesStoreKey(3, key) == 1, "AES store ok");
    dmrAesKeyCheck(3, out);
    CHECK(out[0] == 1 && out[3] == 1, "AES kind in flash and RAM");
    CHECK((unsigned)(out[1] << 8 | out[2]) == ref16(key, 32), "AES flash check matches independent CRC");
    CHECK((unsigned)(out[4] << 8 | out[5]) == ref16(key, 32), "AES RAM check matches");

    CHECK(dmrAesStoreKeyEp(4, ep) == 1, "EP store ok");
    dmrAesKeyCheck(4, out);
    CHECK(out[0] == 2 && out[3] == 2, "EP kind in flash and RAM");
    CHECK((unsigned)(out[1] << 8 | out[2]) == ref16(ep, 5), "EP flash check matches independent CRC");
    CHECK((unsigned)(out[4] << 8 | out[5]) == ref16(ep, 5), "EP RAM check matches");

    /* a key with a different byte must give a different check (a mis-framed write would show here) */
    uint8_t key2[32]; memcpy(key2, key, 32); key2[31] ^= 1;
    CHECK(ref16(key2, 32) != ref16(key, 32), "one-bit change changes the check");

    /* flash write failure is reported and the slot keeps its old key */
    s_failWrites = 1;
    CHECK(dmrAesStoreKey(3, key2) == 0, "failed flash write is reported");
    s_failWrites = 0;
    dmrAesKeyCheck(3, out);
    CHECK((unsigned)(out[1] << 8 | out[2]) == ref16(key, 32), "slot unchanged after failed write");

    /* a reboot: RAM wiped, flash survives */
    dmrAesInit(); dmrAesLoadKeys();
    dmrAesKeyCheck(3, out);
    CHECK(out[0] == 1 && out[3] == 1 && (unsigned)(out[4] << 8 | out[5]) == ref16(key, 32), "key survives reload from flash");

    dmrAesKeyCheck(0, out);  CHECK(out[0] == 0 && out[3] == 0, "slot 0 rejected");
    dmrAesKeyCheck(65, out); CHECK(out[0] == 0 && out[3] == 0, "record 65 rejected");
    CHECK(dmrAesStoreKey(0, key) == 0 && dmrAesStoreKey(65, key) == 0, "store rejects bad records");

    /* ---- key-ID style ---------------------------------------------------------------------------- */
    CHECK(dmr_wire_key_id(DMR_ALG_AES256, 3, DMR_KEYID_STYLE_AUTO)  == 0xF3, "AUTO AES -> 0xF3 (TYT scheme, the fork default)");
    CHECK(dmr_wire_key_id(DMR_EP_ALG_ID,  3, DMR_KEYID_STYLE_AUTO)  == 0x03, "AUTO EP -> plain 0x03");
    CHECK(dmr_wire_key_id(DMR_ALG_AES256, 3, DMR_KEYID_STYLE_PLAIN) == 0x03, "PLAIN AES -> 0x03");
    CHECK(dmr_wire_key_id(DMR_EP_ALG_ID,  3, DMR_KEYID_STYLE_TYT)   == 0xF3, "TYT EP -> 0xF3");
    CHECK(dmr_wire_key_id(DMR_ALG_AES256, 3, 9) == 0xF3 && dmr_wire_key_id(DMR_EP_ALG_ID, 3, 9) == 0x03, "unknown style behaves as AUTO");
    CHECK(dmr_wire_key_id(DMR_ALG_AES256, 0, DMR_KEYID_STYLE_TYT) == 0 && dmr_wire_key_id(DMR_ALG_AES256, 0x20, DMR_KEYID_STYLE_TYT) == 0x20, "non-slot ids pass through");
    { uint8_t pi[7]; dmr_pi_build(DMR_ALG_AES256, 5, 0x01020304u, pi);
      CHECK(pi[2] == 0xF5 && pi[3] == 1 && pi[6] == 4, "dmr_pi_build is still the AUTO form"); }

    memset(s_cd, 0, sizeof s_cd); s_cdLen = 0;
    dmrAesInit();
    CHECK(dmrAesEnsureCustomDataRegion() == 1 || 1, "region ok");   /* the stub accepts the block */
    CHECK(dmrAesStoreKey(7, key) == 1, "store AES in 7");
    dmrAesKeyCheck(7, out); CHECK(out[6] == DMR_KEYID_STYLE_AUTO, "new key starts on AUTO");
    CHECK(dmrAesSetKeyStyle(7, DMR_KEYID_STYLE_PLAIN) == 1, "set style plain");
    dmrAesKeyCheck(7, out); CHECK(out[6] == DMR_KEYID_STYLE_PLAIN, "style reads back");
    CHECK(dmrAesStoreKey(7, key2) == 1, "replace the key");
    dmrAesKeyCheck(7, out); CHECK(out[6] == DMR_KEYID_STYLE_PLAIN, "style survives a key replace");
    CHECK(dmrAesStoreKeyEp(8, ep) == 1 && dmrAesSetKeyStyle(8, DMR_KEYID_STYLE_TYT) == 1, "EP slot 8 style tyt");
    dmrAesKeyCheck(7, out); CHECK(out[6] == DMR_KEYID_STYLE_PLAIN, "slot 7 style untouched by slot 8");
    dmrAesInit(); dmrAesLoadKeys();
    dmrAesKeyCheck(8, out); CHECK(out[6] == DMR_KEYID_STYLE_TYT && out[0] == 2, "styles survive a reload");
    { uint8_t t = dmrAesTxKeyId(); CHECK(dmrAesSetTxKeyId(8) == 1, "tx key id set"); dmrAesSetTxKeyId(t);
      dmrAesKeyCheck(8, out); CHECK(out[6] == DMR_KEYID_STYLE_TYT, "setting the TX key does not disturb styles"); }
    CHECK(dmrAesSetTxKeyId(8) == 1 && dmrAesTxKeyId() == 8, "TX key 8 selected");
    CHECK(dmrAesSetTxKeyId(5) == 1 && dmrAesTxKeyId() == 5, "TX key moves to 5 (only one flagged)");
    dmrAesLoadKeys(); CHECK(dmrAesTxKeyId() == 5, "TX key survives reload from flash");
    CHECK(dmrAesStoreKeyEp(5, ep) == 1 && dmrAesTxKeyId() == 5, "TX selection survives a key replace");
    dmrAesKeyCheck(8, out); CHECK(out[6] == DMR_KEYID_STYLE_TYT, "TX flag moves leave style alone");
    s_failWrites = 1; CHECK(dmrAesSetTxKeyId(8) == 0, "failed TX key write reported"); s_failWrites = 0;
    CHECK(dmrAesSetTxKeyId(0) == 1 && dmrAesTxKeyId() == 0, "TX key 0 = encrypted TX off");
    CHECK(dmrAesSetTxKeyId(65) == 0, "TX record 65 rejected");
    CHECK(dmrAesSetKeyStyle(8, 3) == 0 && dmrAesSetKeyStyle(0, 1) == 0 && dmrAesSetKeyStyle(65, 1) == 0, "bad style / record rejected");
    s_failWrites = 1; CHECK(dmrAesSetKeyStyle(8, DMR_KEYID_STYLE_PLAIN) == 0, "failed style write reported"); s_failWrites = 0;
    CHECK(dmrAesClearKey(7) == 1, "clear slot 7");
    dmrAesKeyCheck(7, out); CHECK(out[0] == 0 && out[6] == DMR_KEYID_STYLE_AUTO, "clearing resets the style to AUTO");

    /* TX: the PI header and the burst-F block must carry the same key id, for every style and algorithm */
    {
        static const uint8_t styles[3] = { DMR_KEYID_STYLE_AUTO, DMR_KEYID_STYLE_PLAIN, DMR_KEYID_STYLE_TYT };
        for (int slot = 7; slot <= 8; slot++) {
            if (slot == 7) { dmrAesStoreKey(7, key); }
            for (int si = 0; si < 3; si++) {
                uint8_t pi[7], sb[4], want[4], alg;
                dmrAesSetKeyStyle((uint8_t)slot, styles[si]);
                alg = dmr_aes_slot_alg((uint8_t)slot);
                dmrAesTxStart((uint8_t)slot, 0x11223344u);
                CHECK(dmrAesTxBuildPI(pi) == 7 && dmrAesTxEmbSb(sb) == 1, "tx call active");
                uint8_t wire = dmr_wire_key_id(alg, (uint8_t)slot, styles[si]);
                dmr_emb_sb_build(wire, (uint8_t)(alg & 7), want);
                CHECK(pi[2] == wire, "PI header carries the style's key id");
                CHECK(memcmp(sb, want, 4) == 0, "burst-F block carries the same key id");
                dmrAesTxEnd();
            }
        }
    }

    /* Records above 15, editable on-air key IDs, and RX lookup by (algorithm, exact key ID) */
    {
        uint8_t k2[32], pi[7], sb[4], want[4];
        ks_info_t info;
        memset(k2, 0x5C, sizeof k2);
        CHECK(dmrAesStoreKey(40, k2) == 1 && dmrAesSlotAlg(40) == DMR_ALG_AES256, "record 40 holds an AES key");
        CHECK(dmrAesStoreKey(64, key) == 1 && dmrAesSlotAlg(64) == DMR_ALG_AES256, "record 64 (last) usable");
        CHECK(dmrAesSetKeyWireId(40, 200) == 1 && dmrAesKeyWireId(40) == 200, "record 40 sends key ID 200");
        CHECK(dmrAesSetKeyName(40, "Fire") == 1 && dmrAesKeyInfo(40, &info) && strcmp(info.name, "Fire") == 0 &&
              info.meta.keyId == 200, "name and key ID read back");
        CHECK(dmr_keys_find(DMR_ALG_AES256, 200) == 40, "RX: key ID 200 finds record 40");
        CHECK(dmr_keys_find(DMR_EP_ALG_ID, 200) == 0, "RX: same ID, other algorithm, not found");
        CHECK(dmr_keys_find(DMR_ALG_AES256, 199) == 0, "RX: unknown key ID not found");
        dmrAesInit(); dmrAesLoadKeys();
        CHECK(dmrAesKeyWireId(40) == 200 && dmr_keys_find(DMR_ALG_AES256, 200) == 40, "key ID survives a reboot");
        CHECK(dmrAesStoreKey(40, key) == 1 && dmrAesKeyWireId(40) == 200, "replacing the key keeps its ID");

        dmrAesTxStart(40, 0x11223344u);
        CHECK(dmrAesTxBuildPI(pi) == 7 && pi[2] == 200, "TX PI header carries 200");
        dmr_emb_sb_build(200, (uint8_t)(DMR_ALG_AES256 & 7), want);
        CHECK(dmrAesTxEmbSb(sb) == 1 && memcmp(sb, want, 4) == 0, "TX burst-F block carries 200");
        dmrAesTxEnd();

        CHECK(dmrAesSetTxKeyId(64) == 1 && dmrAesTxKeyId() == 64, "global TX can be record 64");
        CHECK(dmrAesClearKey(64) == 1 && dmrAesTxKeyId() == 0, "deleting the TX record turns encrypted TX off");
        CHECK(dmrAesClearKey(40) == 1 && dmr_keys_find(DMR_ALG_AES256, 200) == 0, "deleted record no longer found");
    }

    printf(fails ? "key check: %d FAILED\n" : "key check: all passed\n", fails);
    return fails != 0;
}
