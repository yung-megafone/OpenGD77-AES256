/* Host test: the one-time import of the stock TYT key table into the OpenTYT key store.
 *
 * Writes stock-format entries (the 100-byte entries at 0xD9F9C, keys wrapped under the fixed stock
 * constants, written out independently here) into a fake SPI flash, boots the hook, and checks that the
 * store holds the same keys, kinds, names, on-air key IDs and TX selection, that the stock copies are
 * blanked afterwards, that a second boot does not import again, and that a failed store write leaves the
 * stock table untouched.
 * Build: see tests/run_all.sh (needs -DKS_FLASH_BASE=0xF0000 and tests/stubs/keystore_port_flash.c). */
#include <stdio.h>
#include <string.h>
#include "crypto/dmr_aes.h"
#include "crypto/dmr_aes_hook.h"
#include "crypto/dmr_ep.h"
#include "crypto/dmr_tyt_ep.h"
#include "crypto/keystore.h"
#include "functions/codeplug.h"
#include "functions/ticks.h"
#include "hardware/SPI_Flash.h"

#define FLASH_SZ 0x100000
static uint8_t s_flash[FLASH_SZ];
static int s_failWritesFrom = 0x7FFFFFFF;    /* fail every write to an address at or above this */
bool SPI_Flash_read(uint32_t a, uint8_t *b, int n) { if (a + (uint32_t)n > FLASH_SZ) return false; memcpy(b, s_flash + a, (size_t)n); return true; }
bool SPI_Flash_write(uint32_t a, uint8_t *b, int n)
{
    if ((int)a >= s_failWritesFrom || a + (uint32_t)n > FLASH_SZ) return false;
    memcpy(s_flash + a, b, (size_t)n);
    return true;
}
static uint8_t s_cd[1024]; static int s_cdLen;
bool codeplugGetOpenGD77CustomDataBounded(CodeplugCustomDataType_t t, uint8_t *b, int n)
{ (void)t; if (s_cdLen <= 0) return false; memcpy(b, s_cd, (size_t)(n < s_cdLen ? n : s_cdLen)); return true; }
bool codeplugSetOpenGD77CustomData(CodeplugCustomDataType_t t, uint8_t *b, int n)
{ (void)t; memcpy(s_cd, b, (size_t)n); s_cdLen = n; return true; }
uint32_t ticksGetMillis(void) { static uint32_t t = 0; return t += 60; }

/* ---- the stock table, written the way a stock TYT radio writes it ---- */
#define STOCK_BASE 0xD9F9Cu
static const uint8_t kA[32] = {
    0x01,0x23,0x45,0x67,0x89,0xab,0xcd,0xef, 0x23,0x45,0x67,0x89,0xab,0xcd,0xef,0x01,
    0x45,0x67,0x89,0xab,0xcd,0xef,0x01,0x23, 0x67,0x89,0xab,0xcd,0xef,0x01,0x23,0x45 };
static const uint8_t kB[32] = {
    0x45,0x67,0x89,0xab,0xcd,0xef,0x01,0x23, 0x67,0x89,0xab,0xcd,0xef,0x01,0x23,0x45,
    0x15,0x32,0x3a,0x3c,0x3f,0x48,0x60,0x62, 0x65,0x66,0x7f,0x06,0x07,0x08,0x09,0x0a };

static void stockPut(int slot, uint8_t type, const char *name, const uint8_t *key, int len, int style, int tx)
{
    uint8_t *e = s_flash + STOCK_BASE + 100u * (unsigned)slot;
    uint8_t k[32] = { 0 };
    memset(e, 0, 100);
    e[0] = type;
    for (int i = 0; name[i] && i < 16; i++) { e[4 + 2 * i] = (uint8_t)name[i]; }
    memcpy(k, key, (size_t)len);
    for (int i = 0; i < 32; i++) { e[36 + i] = k[31 - i]; }   /* byte-reverse, then ECB halves */
    aes256_ecb_encrypt(kA, e + 36);
    aes256_ecb_encrypt(kB, e + 52);
    if (style >= 0) { e[68] = 0x5A; e[69] = (uint8_t)style; }
    if (tx) { e[70] = 0xA5; }
}

static int stockIsBlank(int slot)
{
    const uint8_t *e = s_flash + STOCK_BASE + 100u * (unsigned)slot;
    uint8_t k[32];
    memcpy(k, e + 36, 32);
    aes256_ecb_decrypt(kA, k);
    aes256_ecb_decrypt(kB, k + 16);
    /* stock's "unset slot" key is 00..0001; the wrap byte-reverses it, so it decrypts to 01 00..00 */
    for (int i = 1; i < 32; i++) { if (k[i]) return 0; }
    return k[0] == 0x01;
}

static int fails;
#define CHECK(c, m) do { if (!(c)) { printf("  FAIL: %s\n", m); fails++; } } while (0)

static void setupStock(const uint8_t *aes, const uint8_t *ep, const uint8_t *tyt, const uint8_t *bp)
{
    memset(s_flash, 0xFF, sizeof s_flash);
    s_cdLen = 0;
    stockPut(2, 0x04, "Ops", aes, 32, 1 /* plain */, 0);
    stockPut(5, 0x21, "XPR", ep, 5, -1, 1 /* TX */);
    stockPut(7, 0xE1, "TYT", tyt, 16, -1, 0);
    stockPut(9, 0x0B, "Scram", bp, 2, -1, 0);
}

int main(void)
{
    uint8_t aes[32], ep[5] = { 1, 2, 3, 4, 5 }, tyt[16], bp[2] = { 0x12, 0x34 }, k[32];
    ks_info_t info;
    for (int i = 0; i < 32; i++) { aes[i] = (uint8_t)(0xA0 + i); }
    for (int i = 0; i < 16; i++) { tyt[i] = (uint8_t)(0x30 + i); }
    printf("stock key table import\n");

    /* 1) import on first boot */
    setupStock(aes, ep, tyt, bp);
    dmrAesInit();
    dmrAesLoadKeys();
    CHECK(ks_state() == KS_INIT_LOADED, "store written");
    CHECK(ks_read_key(2, k) == 32 && memcmp(k, aes, 32) == 0 && ks_meta(2)->kind == KS_KIND_AES256, "AES imported");
    CHECK(ks_read_key(5, k) == 5 && memcmp(k, ep, 5) == 0 && ks_meta(5)->kind == KS_KIND_ARC4, "ARC4 imported");
    CHECK(ks_read_key(7, k) == 16 && memcmp(k, tyt, 16) == 0 && ks_meta(7)->kind == KS_KIND_TYT_EP, "TYT EP imported");
    CHECK(ks_read_key(9, k) == 2 && memcmp(k, bp, 2) == 0 && ks_meta(9)->kind == KS_KIND_TYT_BP, "TYT BP imported");
    CHECK(ks_info(5, &info) && strcmp(info.name, "XPR") == 0, "name imported");
    CHECK(ks_meta(2)->keyId == 2, "AES with Plain style -> key ID 2");
    CHECK(ks_meta(5)->keyId == 5, "ARC4 with Auto style -> key ID 5");
    CHECK(ks_meta(7)->keyId == 0xF7, "TYT EP -> key ID 0xF7");
    CHECK(ks_tx_record() == 5 && dmrAesTxKeyId() == 5, "TX flag imported");
    CHECK(dmrAesSlotAlg(2) == DMR_ALG_AES256 && dmrAesSlotAlg(5) == DMR_EP_ALG_ID &&
          dmrAesSlotAlg(7) == DMR_ALG_TYT_EP && dmrAesSlotAlg(9) == DMR_TYT_BP_ALG_ID, "RAM keys loaded");
    CHECK(dmrAesKeyStyle(2) == DMR_KEYID_STYLE_PLAIN, "style imported");
    CHECK(stockIsBlank(2) && stockIsBlank(5) && stockIsBlank(7) && stockIsBlank(9), "stock copies blanked");
    printf("  %s first-boot import\n", fails ? "FAIL" : "PASS");

    /* 2) next boot: loads the store, imports nothing (a key written to the stock table now is ignored) */
    {
        int f0 = fails;
        uint8_t other[32];
        memset(other, 0x77, 32);
        stockPut(3, 0x04, "Late", other, 32, -1, 0);
        dmrAesInit();
        dmrAesLoadKeys();
        CHECK(ks_meta(3)->kind == KS_KIND_NONE && dmrAesSlotAlg(3) == 0, "no second import");
        CHECK(ks_read_key(2, k) == 32 && memcmp(k, aes, 32) == 0, "store survives a reboot");
        printf("  %s later boots do not import\n", fails == f0 ? "PASS" : "FAIL");
    }

    /* 3) the store cannot be written: the stock table is left alone, and keys still load next time */
    {
        int f0 = fails;
        setupStock(aes, ep, tyt, bp);
        s_failWritesFrom = KS_FLASH_BASE;
        dmrAesInit();
        dmrAesLoadKeys();
        CHECK(ks_state() != KS_INIT_LOADED, "failed write leaves no store");
        CHECK(!stockIsBlank(2) && !stockIsBlank(5), "stock table untouched after a failed import");
        s_failWritesFrom = 0x7FFFFFFF;
        dmrAesInit();
        dmrAesLoadKeys();
        CHECK(ks_read_key(2, k) == 32 && memcmp(k, aes, 32) == 0 && stockIsBlank(2), "import retried and done");
        printf("  %s failed import keeps the stock table\n", fails == f0 ? "PASS" : "FAIL");
    }

    /* 4) an empty stock table: nothing is written */
    {
        int f0 = fails;
        memset(s_flash, 0xFF, sizeof s_flash);
        dmrAesInit();
        dmrAesLoadKeys();
        CHECK(ks_state() == KS_INIT_EMPTY, "empty stock table writes no store");
        uint8_t key[32];
        memset(key, 0x42, 32);
        CHECK(dmrAesStoreKey(12, key) == 1 && ks_meta(12)->kind == KS_KIND_AES256 && ks_meta(12)->keyId == 0xFC,
              "a new AES key in slot 12 goes out as 0xFC (Auto style)");
        CHECK(ks_info(12, &info) && strcmp(info.name, "12") == 0, "a new slot is named after its number");
        CHECK(dmrAesStoreKeyBp(13, (const uint8_t *)"\0\0") == 0, "TYT BP key 0000 refused");
        CHECK(dmrAesSetKeyStyle(12, DMR_KEYID_STYLE_PLAIN) == 1 && ks_meta(12)->keyId == 12, "style change updates the key ID");
        CHECK(dmrAesClearKey(12) == 1 && ks_meta(12)->kind == KS_KIND_NONE, "clear");
        printf("  %s store / style / clear on a fresh radio\n", fails == f0 ? "PASS" : "FAIL");
    }

    if (fails) { printf("%d FAILURE(S)\n", fails); return 1; }
    printf("ALL PASS\n");
    return 0;
}
