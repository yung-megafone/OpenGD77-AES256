/*
 * dmr_tyt_ep.h — TYT "Enhanced Privacy" (TYT EP) voice scrambling: the stock TYT firmware's own
 * "Privacy: Enhanced" mode. NOT Motorola Enhanced Privacy / TYT "Universal RC4" (that is dmr_ep.h).
 *
 * It is scrambling, not encryption: a 128-bit key selects one fixed 49-bit mask, and every voice
 * frame is XORed with that same mask (no IV, no counter). Whoever recovers the 49-bit mask hears every
 * call on that key. Self-contained and independent of the AES-256 path (it has its own AES-128).
 *
 * Scheme (dsd-fme src/crypt-tyt.c tyt_ep_aes_keystream_creation + dsd_mbe.c; verified on stock-TYT
 * captures, see BUILD.md "TYT EP"):
 *   - block = the 16 key bytes REVERSED (block[i] = key[15 - i]);
 *   - out   = AES-128-ENCRYPT(key = 6e028d8acaeb9bbe4272fb82645631fa, block)  (fixed, every radio);
 *   - mask  = the first 49 bits of out, MSB of out[0] first; mask bit i XORs AMBE+2 parameter bit i
 *             (b49[i], the layout dmr_aes_voice_frame uses, which is dsd-fme's ambe_d[i]).
 *   - RX leaves alone frames that ARRIVE as the AMBE+2 silence vector or with bits 24..43 all zero
 *     (dsd-fme's rules); TX XORs every frame.
 *
 * On the air a stock TYT EP call carries no PI header and no Privacy bit (voice LC SVC = 0x00). Its burst-F
 * embedded signalling depends on the Privacy No.; only its first 11 bits read as a DMRA single block (0x78D for
 * No. 1, 0x4AF for No. 8), the rest is not the standard coding and is not reproduced here yet (BUILD.md, "TYT EP",
 * Status: a stock TYT does not yet play OpenTYT's TYT EP calls). Nothing on the air says "TYT EP": a slot's
 * algorithm comes from DMR_ALG_TYT_EP, never from the air.
 *
 * LEGAL: scrambled voice is not legal on amateur bands in most jurisdictions. Commercial/PMR only.
 */
#ifndef DMR_TYT_EP_H
#define DMR_TYT_EP_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define DMR_TYT_EP_KEY_BYTES    16    /* 128-bit key, 32 hex digits */
#define DMR_TYT_EP_MASK_BYTES   7     /* 49 mask bits, MSB-first, low 7 bits of byte 6 unused (zero) */
#define DMR_ALG_TYT_EP          0xE1  /* INTERNAL algorithm id for a TYT EP slot: never transmitted, and
                                       * distinct from every on-air ALG ID (0x21 RC4, 0x22 DES, 0x24/0x25 AES) */
#define DMR_TYT_EP_SB_ALG       5     /* alg field of the single block OpenTYT sends (stock's coding differs, see above) */

/* One AES-128 block encryption (FIPS-197), in place. Exposed for the host tests. */
void dmr_tyt_ep_aes128_encrypt(const uint8_t key[16], uint8_t block[16]);

/* The 49-bit mask for a 128-bit key (key bytes in the order they are written, as in the TYT CPS). */
void dmr_tyt_ep_mask(const uint8_t key[DMR_TYT_EP_KEY_BYTES], uint8_t mask[DMR_TYT_EP_MASK_BYTES]);

/* XOR one 49-bit AMBE frame (b49[0..48], one bit per entry, bit 0 used) with the mask, in place.
 * rx != 0: a frame that arrives as the silence vector or with bits 24..43 zero is left alone.
 * Returns 1 if the frame was XORed, 0 if skipped. Same operation both ways (XOR). */
int dmr_tyt_ep_voice_frame(const uint8_t mask[DMR_TYT_EP_MASK_BYTES], uint16_t *b49, int rx);

/* The key id a TYT EP call announces for a slot: 0xF0 | slot (stock sends 0xF1 for Privacy No. 1). */
static inline uint8_t dmr_tyt_ep_wire_key_id(uint8_t slot) { return (uint8_t)(0xF0u | (slot & 0x0Fu)); }

#ifdef __cplusplus
}
#endif
#endif /* DMR_TYT_EP_H */
