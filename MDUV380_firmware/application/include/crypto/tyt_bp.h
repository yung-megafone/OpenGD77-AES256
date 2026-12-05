/*
 * tyt_bp.h — TYT "Basic Privacy" (16-bit key) voice scrambling.
 *
 * Credit: the keystream derivation (tyt_bp_gamma) is adapted from x27's OpenScanner
 * DEVOICE source (tyt_bp.c)
 *
 * The cipher: a 16-bit "gamma" is derived from the key, nibble by nibble, and repeated
 * MSB-first as a keystream over the 216 raw bits of a voice burst (3 AMBE codewords of 72
 * bits, BEFORE FEC decode / AFTER FEC encode). Codeword 1 of a burst starts 72 bits in,
 * i.e. 8 bits into the 16-bit cycle, so it sees the gamma byte-swapped; codewords 0 and 2
 * start on the cycle. Encrypt and decrypt are the same XOR. There is no PI header, no MI
 * and no late entry: a receiver needs only the key.
 *
 * LEGAL: encrypted voice is illegal on amateur bands (and GMRS) in most jurisdictions.
 */
#ifndef TYT_BP_H
#define TYT_BP_H
#include <stdint.h>

#define TYT_BP_KEY_BYTES   2      /* 16-bit key, stored big-endian (key[0] = high byte, as typed) */
#define TYT_BP_FRAME_BYTES 9      /* one raw 72-bit AMBE codeword, on-air bit order, MSB first */

/* The 16-bit keystream word for a key. */
uint16_t tyt_bp_gamma(uint16_t key);

/* XOR one raw codeword in place. idxInBurst = 0..2 (the codeword's position in its burst). */
void tyt_bp_frame(uint8_t frame[TYT_BP_FRAME_BYTES], uint16_t gamma, int idxInBurst);

#endif
