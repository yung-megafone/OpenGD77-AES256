/* ks_cps.h — the key store over the CPS USB link ('C' commands 0xC0..0xC4).
 *
 * Every request is  'C', sub, args...  and every reply starts with the sub byte. Records are 1..64.
 *
 *   0xC0 INFO                  -> C0 ver state records txRec used nameLen canRead
 *        ver = KS_CPS_VERSION; state = KS_INIT_* (0 loaded, 1 empty, 2 written by another radio);
 *        canRead = 1 when this build answers 0xC3.
 *   0xC1 LIST first count      -> C1 n, then n x 18 bytes:
 *        rec kind keyId flags len name[11] check_hi check_lo
 *        (check = low 16 bits of the CRC-32 of the key bytes, as CPS 0x8D; 0 for an empty record)
 *   0xC2 PUT n tx entry[n]     -> C2 status index
 *        n = 0..KS_CPS_PUT_MAX (0: only set the TX record); tx = global TX record 0..64, or 0xFF to keep it.
 *        entry (48 bytes) = rec kind keyId flags len name[11] key[32]
 *          kind 0        empty the record
 *          len 0         keep the stored key (kind must match it): change the key ID / name only
 *          otherwise     len must be the kind's key length
 *        All entries are checked first; then one flash write applies them all, or none.
 *        index = the failing entry (0-based), 0xFF when the fault is not an entry's.
 *   0xC3 READKEY rec           -> C3 kind len key[32]   (only when built with DMR_KEY_VIEW; else '-')
 *   0xC4 WIPE 'W' 'I' 'P' 'E'  -> C4 status             erase the store: every key, the TX record
 *
 * PUT, READKEY and WIPE touch SPI flash: run them from thread context with interrupts on. */
#ifndef KS_CPS_H
#define KS_CPS_H
#include <stdint.h>

#define KS_CPS_VERSION    1
#define KS_CPS_ENTRY      48
#define KS_CPS_LIST_ENTRY 18
#define KS_CPS_PUT_MAX    40      /* 4 + 40 x 48 = 1924 bytes: fits the 2048-byte request buffer */

#define KS_CPS_INFO       0xC0
#define KS_CPS_LIST       0xC1
#define KS_CPS_PUT        0xC2
#define KS_CPS_READKEY    0xC3
#define KS_CPS_WIPE       0xC4

enum
{
	KS_CPS_OK = 0,
	KS_CPS_BAD_REQUEST,     /* n out of range (or 0 with no TX record), bad wipe magic */
	KS_CPS_BAD_RECORD,      /* rec not 1..64, or the same record twice in one PUT */
	KS_CPS_BAD_KIND,        /* unknown or reserved kind */
	KS_CPS_BAD_LEN,         /* len is neither 0 nor the kind's key length */
	KS_CPS_NOTHING_TO_KEEP, /* len 0, but the record holds no key of that kind */
	KS_CPS_WEAK_KEY,        /* a TYT BP key of 0000 (scrambles nothing) */
	KS_CPS_BAD_TX,          /* tx out of range, or names a record left empty */
	KS_CPS_WRITE_FAILED,    /* the flash write or its read-back failed: the store is unchanged */
};

/* Total request length for a sub command, from its first bytes (the USB layer waits for this many);
 * 0 = a single packet is enough. */
int ksCpsRequestLength(const uint8_t *req, int have);

/* Handle one request; writes the reply and returns its length (0 = not a key store command). */
int ksCpsCommand(const uint8_t *req, uint8_t *reply, int replyMax);

#endif
