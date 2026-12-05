/* Host test of TYT Basic Privacy: the cipher core (tyt_bp.c) and its path through the real hook
 * (dmr_aes_hook.c), driven the way HR-C6000.c / codecDecode / codecEncodeBlock call it.
 *
 * Ground truth: ref_decrypt() below is x27's OpenScanner DEVOICE routine (tyt_bp.c,
 * calc_tyt_gamma + tytera_bp_decrypt, with convert_u32_to_bits inlined). It
 * works bit by bit on the unpacked 72-bit codeword; tyt_bp_frame() works on the packed 9 bytes.
 * The test checks they agree for every key nibble pattern, burst position and many frames.
 * NOT covered here: that a stock TYT's BP voice decodes (needs an on-air capture with a known
 * key), the key's byte order as the TYT CPS shows it, or what a stock TYT puts in the LC for BP.
 *
 * Build: gcc -O2 -Wall -Itests/stubs -Iapplication/include -o /tmp/test_tyt_bp tests/test_tyt_bp.c \
 *          application/source/crypto/dmr_aes_hook.c application/source/crypto/dmr_aes.c \
 *          application/source/crypto/dmr_ep.c application/source/crypto/tyt_bp.c
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "crypto/dmr_aes.h"
#include "crypto/dmr_aes_hook.h"
#include "crypto/tyt_bp.h"
#include "functions/codeplug.h"
#include "functions/ticks.h"
#include "hardware/SPI_Flash.h"

bool SPI_Flash_read(uint32_t a, uint8_t *b, int n) { (void)a; memset(b, 0xFF, (size_t)n); return true; }
bool SPI_Flash_write(uint32_t a, uint8_t *b, int n) { (void)a; (void)b; (void)n; return true; }
bool codeplugGetOpenGD77CustomDataBounded(CodeplugCustomDataType_t t, uint8_t *b, int n) { (void)t; (void)b; (void)n; return false; }
bool codeplugSetOpenGD77CustomData(CodeplugCustomDataType_t t, uint8_t *b, int n) { (void)t; (void)b; (void)n; return false; }
uint32_t ticksGetMillis(void) { static uint32_t t = 0; return t += 60; }

static uint8_t s_keyHint = 0;
uint8_t dmrAesRxKeyHint(void) { return s_keyHint; }

static int fails = 0;
static void check(const char *name, int ok) { if (!ok) { printf("  FAIL %s\n", name); fails++; } else { printf("  PASS %s\n", name); } }

/* ---- x27's DEVOICE reference (bit level) ---- */
static uint16_t ref_gamma(uint16_t key)
{
    uint16_t res = 0;
    for (uint8_t i = 0; i < 4; i++) { res <<= 4; res |= (((key & 0xf) * 0x222) & 0x1284) % 63; key >>= 4; }
    return res;
}
static void ref_decrypt(uint8_t *bits72, uint16_t key, uint8_t frame)
{
    uint16_t gamma = ref_gamma(key);
    uint8_t x[80];
    for (int i = 0; i < 5; i++)
        for (int b = 0; b < 16; b++) x[i * 16 + b] = (gamma >> (15 - b)) & 1;   /* convert_u32_to_bits(gamma, .., 16) */
    for (int i = 0; i < 72; i++) bits72[i] ^= x[i + (frame == 1 ? 8 : 0)];
}
static void unpack(const uint8_t *by, uint8_t *bits) { for (int i = 0; i < 72; i++) bits[i] = (by[i >> 3] >> (7 - (i & 7))) & 1; }

/* An LC as HR-C6000.c hands it to dmrAesRxPI: FLCO group call, FID, service options. */
static void feed_lc(int privacy)
{
    uint8_t lc[12] = { 0x00, 0x10, (uint8_t)(privacy ? 0x40 : 0x00), 0, 0x25, 0xBD, 0, 0, 1, 0, 0, 0 };
    dmrAesRxPI(lc, 12);
}

static const uint8_t SIL9[9] = { 0xB9, 0xE8, 0x81, 0x52, 0x61, 0x73, 0x00, 0x2A, 0x6B };

int main(void)
{
    printf("TYT Basic Privacy self-test\n");
    srand(1234);

    /* 1) gamma matches the reference for every key */
    {
        int ok = 1;
        for (uint32_t k = 0; k <= 0xFFFF; k++) { if (tyt_bp_gamma((uint16_t)k) != ref_gamma((uint16_t)k)) { ok = 0; break; } }
        check("gamma == DEVOICE calc_tyt_gamma (all 65536 keys)", ok);
    }

    /* 2) byte-level frame XOR == DEVOICE bit-level decrypt, all burst positions */
    {
        int ok = 1;
        for (int t = 0; t < 20000 && ok; t++)
        {
            uint16_t key = (uint16_t)rand();
            int idx = t % 3;
            uint8_t fr[9], bits[72], got[72];
            for (int i = 0; i < 9; i++) fr[i] = (uint8_t)rand();
            unpack(fr, bits);
            ref_decrypt(bits, key, (uint8_t)idx);
            tyt_bp_frame(fr, tyt_bp_gamma(key), idx);
            unpack(fr, got);
            ok = (memcmp(bits, got, 72) == 0);
        }
        check("frame XOR == DEVOICE tytera_bp_decrypt (random frames, idx 0..2)", ok);
    }

    /* 3) the 3 codewords of a burst carry one continuous 16-bit keystream */
    {
        uint8_t burst[27] = { 0 };
        uint16_t g = tyt_bp_gamma(0x1234);
        for (int k = 0; k < 3; k++) tyt_bp_frame(burst + 9 * k, g, k);
        int ok = 1;
        for (int i = 0; i < 27; i++) ok &= (burst[i] == (((i & 1) == 0) ? (uint8_t)(g >> 8) : (uint8_t)g));
        check("burst keystream is gamma repeated over 216 bits", ok);
    }

    /* ---- through the hook ---- */
    dmrAesInit();
    dmr_aes_clear_keys();
    const uint8_t key2[2] = { 0x12, 0x34 };
    dmrAesSetKeyRamBp(3, key2);
    check("slot 3 reports TYT BP", dmr_aes_slot_alg(3) == DMR_TYT_BP_ALG_ID);
    check("BP key value is high byte first", dmr_aes_bp_key(3) == 0x1234);
    check("BP slot is not a late-entry fallback key", dmr_aes_first_keyid() < 0);

    /* 4) TX: BP key -> privacy TX, but no AES/EP machinery (PI header, late entry, EMB) */
    uint8_t plain[3][9], air[3][9];
    for (int k = 0; k < 3; k++) for (int i = 0; i < 9; i++) plain[k][i] = (uint8_t)rand();
    dmrAesTxStart(3, 0xDEADBEEF);
    check("BP TX: dmrAesTxActive() == 0 (no PI header / late entry)", dmrAesTxActive() == 0);
    check("BP TX: dmrAesTxPrivacyActive() == 1 (LC privacy flags, tail)", dmrAesTxPrivacyActive() == 1);
    {
        uint8_t pi[7];
        check("BP TX: no PI header built", dmrAesTxBuildPI(pi) == 0);
    }
    for (int k = 0; k < 3; k++) { memcpy(air[k], plain[k], 9); dmrAesTxRawFrame(air[k]); }
    {
        int ok = 1; uint16_t g = tyt_bp_gamma(0x1234);
        for (int k = 0; k < 3; k++) { uint8_t e[9]; memcpy(e, plain[k], 9); tyt_bp_frame(e, g, k); ok &= (memcmp(e, air[k], 9) == 0); }
        check("BP TX: codewords scrambled at burst positions 0,1,2", ok);
    }
    dmrAesTxEnd();
    check("BP TX end: privacy off", dmrAesTxPrivacyActive() == 0);
    dmrAesTxStart(0, 0);
    {
        uint8_t f[9]; memcpy(f, plain[0], 9); dmrAesTxRawFrame(f);
        check("clear TX: codeword untouched", memcmp(f, plain[0], 9) == 0);
    }

    /* 5) RX: LC privacy + channel key BP -> descramble; round trip with our TX */
    s_keyHint = 3;
    feed_lc(1);
    {
        int ok = 1;
        for (int k = 0; k < 3; k++) { uint8_t f[9]; memcpy(f, air[k], 9); dmrAesRxRawFrame(f, k); ok &= (memcmp(f, plain[k], 9) == 0); }
        check("BP RX: our TX descrambles back to the plaintext", ok);
    }
    {
        uint8_t f[9]; memcpy(f, SIL9, 9); dmrAesRxRawFrame(f, 1);
        check("BP RX: clear AMBE silence left alone", memcmp(f, SIL9, 9) == 0);
    }
    {
        uint16_t b49[49]; for (int i = 0; i < 49; i++) b49[i] = (uint16_t)(i & 1);
        uint16_t c49[49]; memcpy(c49, b49, sizeof b49);
        dmrAesRxCodecFrame(b49, 0);
        check("BP RX: 49-bit codec layer neither mutes nor alters", memcmp(b49, c49, sizeof b49) == 0);
    }

    /* 6) RX gating */
    feed_lc(0);
    {
        uint8_t f[9]; memcpy(f, air[0], 9); dmrAesRxRawFrame(f, 0);
        check("clear LC: no descramble", memcmp(f, air[0], 9) == 0);
    }
    feed_lc(1);
    dmrAesRxEnd();
    {
        uint8_t f[9]; memcpy(f, air[0], 9); dmrAesRxRawFrame(f, 0);
        check("after call end: no descramble", memcmp(f, air[0], 9) == 0);
    }
    s_keyHint = 0;
    feed_lc(1);
    {
        uint8_t f[9]; memcpy(f, air[0], 9); dmrAesRxRawFrame(f, 0);
        check("encrypted LC but channel key not BP: no descramble", memcmp(f, air[0], 9) == 0);
    }
    dmrAesRxEnd();

    if (fails) { printf("%d FAILURE(S)\n", fails); return 1; }
    printf("ALL PASS\n");
    return 0;
}
