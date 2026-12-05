/* tyt_bp.c — TYT Basic Privacy voice scrambling. See tyt_bp.h.
 *
 * tyt_bp_gamma() is adapted from x27's OpenScanner DEVOICE (tyt_bp.c, calc_tyt_gamma),
 * used with the author's permission.
 */
#include "crypto/tyt_bp.h"

uint16_t tyt_bp_gamma(uint16_t key)
{
    /* Each key nibble, lowest first, maps through ((n * 0x222) & 0x1284) % 63 to one gamma
     * nibble; the lowest key nibble ends up as the HIGHEST gamma nibble. */
    uint16_t res = 0;
    for (int i = 0; i < 4; i++)
    {
        res = (uint16_t)(res << 4);
        res |= (uint16_t)(((((uint32_t)key & 0xFu) * 0x222u) & 0x1284u) % 63u);
        key = (uint16_t)(key >> 4);
    }
    return res;
}

void tyt_bp_frame(uint8_t frame[TYT_BP_FRAME_BYTES], uint16_t gamma, int idxInBurst)
{
    /* The keystream is gamma repeated MSB-first from the start of the burst. A codeword is
     * 9 bytes, so codeword k begins at byte 9k of the burst: an odd byte offset (codeword 1)
     * starts on the gamma's low byte. Same as DEVOICE's bit-level loop with its 8-bit shift
     * for frame 1. */
    uint8_t hi = (uint8_t)(gamma >> 8), lo = (uint8_t)gamma;
    int odd = (idxInBurst == 1);
    for (int i = 0; i < TYT_BP_FRAME_BYTES; i++)
    {
        frame[i] ^= (((i + odd) & 1) == 0) ? hi : lo;
    }
}
