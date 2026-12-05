/* Host test of TYT "Enhanced Privacy" (TYT EP): the crypto core (AES-128, the 49-bit mask, the frame XOR and its
 * receive skip rules) against FIPS-197, dsd-fme's own output and REAL frames from a stock TYT MD-UV390 Plus
 * (key 00..01, decoded with dsd-fme 85266d7 -Z), and the hook: key store, key check, slot algorithm, TX (no AES
 * signalling, the burst-F single block, scrambling) and RX (keyed by the channel, never on a signalled call).
 * Build: gcc -O2 -Wall -Itests/stubs -Iapplication/include -o /tmp/test_tyt_ep tests/test_tyt_ep.c \
 *          application/source/crypto/dmr_aes_hook.c application/source/crypto/dmr_aes.c \
 *          application/source/crypto/dmr_ep.c application/source/crypto/dmr_tyt_ep.c */
#include <stdio.h>
#include <string.h>
#include "crypto/dmr_aes.h"
#include "crypto/dmr_aes_hook.h"
#include "crypto/dmr_tyt_ep.h"
#include "functions/codeplug.h"
#include "functions/ticks.h"
#include "hardware/SPI_Flash.h"

/* RAM-backed SPI flash and custom-data store, as in test_key_check.c */
#define FLASH_SZ 0x100000
static uint8_t s_flash[FLASH_SZ];
bool SPI_Flash_read(uint32_t a, uint8_t *b, int n) { if (a + (uint32_t)n > FLASH_SZ) return false; memcpy(b, s_flash + a, (size_t)n); return true; }
bool SPI_Flash_write(uint32_t a, uint8_t *b, int n) { if (a + (uint32_t)n > FLASH_SZ) return false; memcpy(s_flash + a, b, (size_t)n); return true; }
static uint8_t s_cd[1024]; static int s_cdLen;
bool codeplugGetOpenGD77CustomDataBounded(CodeplugCustomDataType_t t, uint8_t *b, int n)
{ (void)t; if (s_cdLen <= 0) return false; memcpy(b, s_cd, (size_t)(n < s_cdLen ? n : s_cdLen)); return true; }
bool codeplugSetOpenGD77CustomData(CodeplugCustomDataType_t t, uint8_t *b, int n)
{ (void)t; if (n > (int)sizeof s_cd) return false; memcpy(s_cd, b, (size_t)n); s_cdLen = n; return true; }
uint32_t ticksGetMillis(void) { static uint32_t t = 0; return t += 60; }

/* The channel's key (HR-C6000.c defines the real one; the hook's weak default returns 0). */
static uint8_t s_hint;
uint8_t dmrAesRxKeyHint(void) { return s_hint; }

static int fails;
#define CHECK(c, m) do { if (!(c)) { printf("  FAIL: %s\n", m); fails++; } } while (0)

static unsigned ref16(const uint8_t *p, int n)     /* zlib CRC-32, low 16 bits, written out independently */
{
    unsigned long c = 0xFFFFFFFFul;
    for (int i = 0; i < n; i++) { c ^= p[i]; for (int b = 0; b < 8; b++) c = (c & 1) ? (c >> 1) ^ 0xEDB88320ul : c >> 1; }
    return (unsigned)((~c) & 0xFFFF);
}
/* dsd-fme prints a 49-bit frame as 14 hex digits: the 49 bits, MSB first, then 7 zero bits. */
static void to_b49(unsigned long long v56, uint16_t b[49]) { for (int i = 0; i < 49; i++) b[i] = (uint16_t)((v56 >> (55 - i)) & 1u); }
static int eq_b49(const uint16_t *a, unsigned long long v56) { for (int i = 0; i < 49; i++) if ((a[i] & 1u) != ((v56 >> (55 - i)) & 1u)) return 0; return 1; }
static void hex16(const char *h, uint8_t out[16]) { for (int i = 0; i < 16; i++) { unsigned v; sscanf(h + 2 * i, "%2x", &v); out[i] = (uint8_t)v; } }

/* Real stock-TYT frames, key 00000000000000000000000000000001: { ciphertext (on air), plaintext } */
static const unsigned long long REAL[][2] = {
    { 0xB28495FF06FF00ULL, 0xC0996682578900ULL },   /* frame 0 */
    { 0xB22CD8EF5AD680ULL, 0xC0312B920BA080ULL },   /* frame 1 */
    { 0x8A3EE354F52200ULL, 0xF8231029A45400ULL },   /* frame 17 */
    { 0xC02100BAFFDE80ULL, 0xB23CF3C7AEA880ULL },   /* frame 200 */
    { 0xCA3E9451F23800ULL, 0xB823672CA34E00ULL },   /* frame 593 */
};
#define NREAL ((int)(sizeof REAL / sizeof REAL[0]))
#define SILENCE56 0xF801A99F8CE080ULL

int main(void)
{
    uint8_t k[16], blk[16], mask[7];
    uint16_t b[49];
    printf("TYT EP self-test\n");

    /* 1) AES-128, FIPS-197 appendix C.1 */
    hex16("000102030405060708090a0b0c0d0e0f", k);
    hex16("00112233445566778899aabbccddeeff", blk);
    dmr_tyt_ep_aes128_encrypt(k, blk);
    uint8_t want[16]; hex16("69c4e0d86a7b0430d8cdb78070b4c55a", want);
    CHECK(memcmp(blk, want, 16) == 0, "AES-128 FIPS-197 C.1");

    /* 2) the mask, against outputs of dsd-fme's own crypt-aes.c (tyt_ep_aes_keystream_creation's steps) */
    hex16("736B9A9C5645288B243AD5CB8701EF8A", k);       /* dsd-fme's -5 help example */
    dmr_tyt_ep_mask(k, mask);
    { const uint8_t m[7] = { 0x18, 0xC0, 0xA0, 0xED, 0x45, 0xAC, 0x80 }; CHECK(memcmp(mask, m, 7) == 0, "mask, dsd-fme example key"); }
    hex16("00000000000000000000000000000001", k);
    dmr_tyt_ep_mask(k, mask);
    { const uint8_t m[7] = { 0x72, 0x1D, 0xF3, 0x7D, 0x51, 0x76, 0x00 }; CHECK(memcmp(mask, m, 7) == 0, "mask, key 00..01"); }

    /* 3) real stock frames: descramble (rx) gives the plaintext, scramble (tx) gives what was on the air */
    for (int i = 0; i < NREAL; i++)
    {
        to_b49(REAL[i][0], b); CHECK(dmr_tyt_ep_voice_frame(mask, b, 1) == 1 && eq_b49(b, REAL[i][1]), "real frame descrambles");
        to_b49(REAL[i][1], b); CHECK(dmr_tyt_ep_voice_frame(mask, b, 0) == 1 && eq_b49(b, REAL[i][0]), "real frame scrambles");
    }

    /* 4) receive skip rules (dsd-fme's): silence and bits 24..43 zero are left alone on RX, XORed on TX */
    to_b49(SILENCE56, b); CHECK(dmr_tyt_ep_voice_frame(mask, b, 1) == 0 && eq_b49(b, SILENCE56), "RX leaves silence alone");
    to_b49(SILENCE56, b); CHECK(dmr_tyt_ep_voice_frame(mask, b, 0) == 1 && !eq_b49(b, SILENCE56), "TX scrambles silence");
    to_b49(0xFF000000000080ULL, b); CHECK(dmr_tyt_ep_voice_frame(mask, b, 1) == 0, "RX leaves a bits-24..43-zero frame alone");
    CHECK(dmr_tyt_ep_wire_key_id(1) == 0xF1 && dmr_tyt_ep_wire_key_id(13) == 0xFD, "wire key id 0xF0|slot");

    /* 5) key store through the hook */
    memset(s_flash, 0xFF, sizeof s_flash);
    dmrAesInit();
    dmrAesLoadKeys();
    uint8_t key01[16]; hex16("00000000000000000000000000000001", key01);
    uint8_t aes[32]; for (int i = 0; i < 32; i++) aes[i] = (uint8_t)(0x40 + i);
    CHECK(dmrAesStoreKeyTytEp(4, key01) == 1, "store TYT EP key in slot 4");
    CHECK(dmrAesStoreKey(5, aes) == 1, "store AES key in slot 5");
    CHECK(dmrAesStoreKeyTytEp(65, key01) == 0 && dmrAesStoreKeyTytEp(0, key01) == 0, "bad slot refused");
    CHECK(dmrAesSlotAlg(4) == DMR_ALG_TYT_EP && dmr_keys_find(DMR_ALG_AES256, 0xF4) == 0, "record 4: TYT EP, never found for an AES call");
    CHECK(dmrAesSlotAlg(5) == DMR_ALG_AES256 && dmrAesSlotAlg(6) == 0 && dmr_keys_wire_id(4) == 0xF4, "record algorithms, TYT EP sends 0xF4");
    uint8_t chk[7]; dmrAesKeyCheck(4, chk);
    unsigned c16 = ref16(key01, 16);
    CHECK(chk[0] == 3 && chk[3] == 3, "key check reports kind 3 in flash and RAM");
    CHECK((unsigned)((chk[1] << 8) | chk[2]) == c16 && (unsigned)((chk[4] << 8) | chk[5]) == c16, "key check = CRC-32 of the 16 key bytes");
    { uint8_t v[32]; CHECK(dmrAesViewKey(4, v) == 3 && memcmp(v, key01, 16) == 0, "view key: kind 3, the key"); }
    CHECK(dmr_keys_kind(4) == DMR_KEY_TYT_EP && dmr_keys_kind(5) == DMR_KEY_AES256 && dmr_keys_kind(6) == DMR_KEY_NONE, "record kinds");
    dmrAesInit(); dmrAesLoadKeys();                    /* survives a reboot: reloaded from flash */
    CHECK(dmrAesSlotAlg(4) == DMR_ALG_TYT_EP, "reloaded after reboot");

    /* 6) TX: no AES signalling, the single block names the key, the voice is scrambled */
    dmrAesTxStart(4, 0x12345678u);
    CHECK(!dmrAesTxActive(), "TYT EP TX is not an AES stream (no PI header, no Privacy bit, no late entry)");
    CHECK(dmrAesTxTytActive(), "TYT EP TX active (keeps the call tail scrambled)");
    { uint8_t sb[4], ref[4]; dmr_emb_sb_build(0xF4, 5, ref);
      CHECK(dmrAesTxEmbSb(sb) == 1 && memcmp(sb, ref, 4) == 0, "burst-F single block: alg 5, key 0xF4"); }
    to_b49(REAL[0][1], b); dmrAesTxCodecFrame(b); CHECK(eq_b49(b, REAL[0][0]), "TX scrambles like the stock radio");
    { uint16_t m72[72]; memset(m72, 0, sizeof m72); dmrAesTxStuffMI(m72); int z = 1; for (int i = 0; i < 72; i++) z &= (m72[i] == 0);
      CHECK(z, "no late-entry MI stuffed"); }
    dmrAesTxEnd();
    CHECK(!dmrAesTxTytActive(), "TYT EP TX ends with the call");
    { uint8_t sb[4]; CHECK(dmrAesTxEmbSb(sb) == 0, "single block stops at call end"); }
    to_b49(REAL[0][1], b); dmrAesTxCodecFrame(b); CHECK(eq_b49(b, REAL[0][1]), "TX clear after call end");
    dmrAesTxStart(5, 0x12345678u);
    CHECK(dmrAesTxActive(), "an AES slot still starts an AES stream");
    to_b49(REAL[0][1], b); dmrAesTxCodecFrame(b); CHECK(!eq_b49(b, REAL[0][0]), "AES slot is not TYT EP");
    dmrAesTxEnd();
    dmrAesTxStart(0, 0); { uint8_t sb[4]; CHECK(!dmrAesTxActive() && dmrAesTxEmbSb(sb) == 0, "key 0: clear"); }

    /* 7) RX: keyed by the channel; never on a call whose LC says encrypted */
    dmrAesRxEnd();
    s_hint = 4;
    for (int i = 0; i < NREAL; i++) { to_b49(REAL[i][0], b); dmrAesRxCodecFrame(b, i % 3); CHECK(eq_b49(b, REAL[i][1]), "RX on a TYT EP channel descrambles"); }
    { const uint8_t lcEnc[9] = { 0x00, 0x00, 0x40, 0, 0, 1, 0, 0, 0x45 };   /* group call, SVC Privacy */
      dmrAesRxPI(lcEnc, 9);
      to_b49(REAL[0][0], b); dmrAesRxCodecFrame(b, 0); CHECK(!eq_b49(b, REAL[0][1]), "a call with the Privacy bit is not TYT EP"); }
    dmrAesRxEnd();
    { const uint8_t lcClr[9] = { 0x00, 0x00, 0x00, 0, 0, 1, 0, 0, 0x45 };   /* SVC 0x00, as a stock TYT EP call */
      dmrAesRxPI(lcClr, 9);
      to_b49(REAL[1][0], b); dmrAesRxCodecFrame(b, 0); CHECK(eq_b49(b, REAL[1][1]), "LC SVC 0x00 call on a TYT EP channel descrambles"); }
    dmrAesRxEnd();
    s_hint = 0; to_b49(REAL[0][0], b); dmrAesRxCodecFrame(b, 0); CHECK(eq_b49(b, REAL[0][0]), "no channel key: untouched");
    s_hint = 5; to_b49(REAL[0][0], b); dmrAesRxCodecFrame(b, 0); CHECK(eq_b49(b, REAL[0][0]), "AES channel key: not TYT EP");
    s_hint = 4; to_b49(SILENCE56, b); dmrAesRxCodecFrame(b, 0); CHECK(eq_b49(b, SILENCE56), "RX silence left alone via the hook");

    if (fails) { printf("%d FAILURE(S)\n", fails); return 1; }
    printf("ALL PASS\n");
    return 0;
}
