/* Glue between OpenGD77 HR-C6000 DMR path and the DMRA AES-256 module.
 * Always compiled in; the RX/TX hooks are no-ops until an encrypted call is active. */
#ifndef DMR_AES_HOOK_H
#define DMR_AES_HOOK_H
#include <stdint.h>
#include "crypto/keystore.h"
/* Keys are numbered by key RECORD, 1..KS_MAX_RECORDS (64); 0 means "none" (clear) everywhere. A record holds
 * one key of one kind and the key ID it is known by on the air (editable, 0..255). The keyId parameters
 * below are record numbers. */
void dmrAesInit(void);   /* zero AES state at boot (.ccmram is not startup-initialized) */
void dmrAesSetKeyRam(uint8_t keyId, const uint8_t *key32); /* RAM-only key load (bench) */
void dmrAesLoadKeys(void);
int  dmrAesStoreKey(uint8_t keyId, const uint8_t *key32);
/* Motorola/DMRA Enhanced Privacy (RC4) keys: 5 bytes. See dmr_ep.h. */
void dmrAesSetKeyRamEp(uint8_t keyId, const uint8_t *key5); /* RAM-only key load (bench) */
int  dmrAesStoreKeyEp(uint8_t keyId, const uint8_t *key5);  /* persistent; UI/main-loop context only */
/* TYT Basic Privacy keys: 2 bytes, high byte first (the 4 hex digits as typed). See tyt_bp.h. */
void dmrAesSetKeyRamBp(uint8_t keyId, const uint8_t *key2); /* RAM-only key load (bench) */
int  dmrAesStoreKeyBp(uint8_t keyId, const uint8_t *key2);  /* persistent; UI/main-loop context only */
/* TYT "Enhanced Privacy" (TYT EP, the stock TYT firmware's own mode, see dmr_tyt_ep.h): 16 bytes. Not
 * Motorola EP above. Persistent; UI/main-loop context only (computes the record's mask). */
int  dmrAesStoreKeyTytEp(uint8_t keyId, const uint8_t *key16);
/* A record's algorithm: DMR_ALG_AES256, DMR_EP_ALG_ID (0x21), DMR_ALG_TYT_EP (0xE1, internal),
 * DMR_TYT_BP_ALG_ID (0x0B, internal), or 0 if empty. */
uint8_t dmrAesSlotAlg(uint8_t keyId);
/* TX key selection: 0 = encrypted TX disabled, otherwise the keyId to transmit with. */
uint8_t dmrAesTxKeyId(void);
int     dmrAesSetTxKeyId(uint8_t keyId);
/* On-radio key management (UI/main-loop context only — these do SPI-flash writes
 * that use osDelay, so they must NOT run from the CPS critical section). */
int      dmrAesEnsureCustomDataRegion(void); /* write the "OpenGD77" magic on a blank custom-data region */
int      dmrAesClearKey(uint8_t keyId);      /* clear the stored key for keyId */
/* Key check for the host loader (CPS 0x8D): out[0]=kind in flash (0 none,1 AES,2 EP,3 TYT EP,4 TYT BP), out[1..2]=check of
 * the flash copy, out[3]=kind in RAM, out[4..5]=check of the RAM copy, out[6]=key-ID style in use. A check is the low 16 bits of the
 * CRC-32 of the key bytes (32 for AES, 5 for EP, 16 for TYT EP, 2 for TYT BP), big-endian; 0 when the kind is 0. Never returns key bytes. */
void dmrAesKeyCheck(uint8_t keyId, uint8_t out[7]);

/* ---- DEV BUILD: show a stored key on the radio's own screen -------------------------------------
 * 1 = the Crypto Keys menu gets a "View key" entry that prints the slot's key bytes in hex.
 * That is a deliberate hole (anyone holding the radio can read the keys), meant only for bringing up a
 * key and checking it loaded before on-air testing. Build releases with  -DDMR_KEY_VIEW=0 . */
#ifndef DMR_KEY_VIEW
#define DMR_KEY_VIEW 1
#endif
#if DMR_KEY_VIEW
/* Reads record keyId from the key store into key[] (32 bytes; an EP key uses the first 5, a TYT EP key the first 16,
 * a TYT BP key the first 2). Returns 0 = empty, 1 = AES-256, 2 = EP, 3 = TYT EP, 4 = TYT BP. The caller must
 * wipe key[] after use. */
int dmrAesViewKey(uint8_t keyId, uint8_t key[32]);
#endif
/* A record's on-air key ID (PI header, burst-F single block), and setting it; the key stays. A new key
 * gets its kind's default: AES-256 0xF0|record (record < 16), ARC4 the record number, TYT EP 0xF0|(record & 15).
 * Set* writes flash: thread context only. */
uint8_t dmrAesKeyWireId(uint8_t keyId);
int     dmrAesSetKeyWireId(uint8_t keyId, uint8_t wireId);   /* 1 = stored */
int     dmrAesSetKeyName(uint8_t keyId, const char *name);   /* up to KS_NAME_LEN characters */
int     dmrAesKeyInfo(uint8_t keyId, ks_info_t *out);        /* kind, key ID, name; 0 if empty */
/* Key store access for the CPS key commands (ks_cps.c); thread context only. Batch: see ks_write_batch. */
int     dmrAesKeysBatch(ks_source_fn src, void *ctx, int txRecord);   /* 1 = written and read back */
int     dmrAesKeysWipe(void);                                         /* erase every key and the TX record */
int     dmrAesKeysState(void);                                        /* KS_INIT_* */
/* Older style-based setting (CPS 0x8E, DMR_KEYID_STYLE_*): PLAIN = the record number, TYT = 0xF0|number,
 * AUTO = the kind's default. dmrAesKeyStyle() is the style last set this way (the 0x8D key check reports it). */
uint8_t dmrAesKeyStyle(uint8_t keyId);
int     dmrAesSetKeyStyle(uint8_t keyId, uint8_t style);   /* 1 = stored */
/* RX. Decryption is applied in the codec at the 49-bit decoded-AMBE layer
 * (dmrAesRxCodecFrame), NOT on the 27 raw FEC octets. The HR-C6000 ISR calls
 * dmrAesRxBurst(seq) per voice burst to advance the superframe/keystream offset;
 * codecDecode calls dmrAesRxCodecFrame per decoded AMBE frame. */
void dmrAesRxPI(const uint8_t *pi, int len);
void dmrAesRxBurst(int seq);                       /* per voice burst (seq 1..6) */
void dmrAesRxLateEntry(int seq, const uint8_t *ambe27); /* read Late-Entry MI bits from a burst */
uint8_t dmrAesRxKeyHint(void);  /* key id to try first on a late-entry bootstrap (the current channel's
                                 * key, else the global TX key), 0 = none; defined in HR-C6000.c, weak
                                 * default in the hook returns 0 */
void dmrAesRxCodecFrame(uint16_t *b49, int idxInBurst); /* per decoded AMBE frame (idx 0..2) */
/* TYT Basic Privacy works on the RAW 9-byte codeword (before FEC decode / after FEC encode).
 * RX: called before the codeword is decoded (clear AMBE silence is left alone). TX: called after
 * the codeword is packed. */
void dmrAesRxRawFrame(uint8_t *frame9, int idxInBurst);
void dmrAesTxRawFrame(uint8_t *frame9);
int  dmrAesTxPrivacyActive(void);                  /* any encrypted TX, TYT BP included */
void dmrAesRxEnd(void);
/* TX */
void dmrAesTxStart(uint8_t keyId, uint32_t miSeed);
int  dmrAesTxBuildPI(uint8_t *piOut7);
void dmrAesTxVoice(uint8_t *ambe, int seq);
void dmrAesTxCodecFrame(uint16_t *b49);            /* encrypt 49 AMBE params during encode */
void dmrAesTxStuffMI(uint16_t *b72);               /* stuff Late-Entry MI into post-ECC codeword */
int  dmrAesTxActive(void);
int  dmrAesTxTytActive(void);                      /* the current TX call scrambles with TYT EP (no AES stream) */
void dmrAesTxEnd(void);
int  dmrAesTxEmbSb(uint8_t out4[4]);               /* burst-F EMB Late-Entry Single Block (alg/key) */
#ifdef DMR_AES_DIAG_PATTERN
int  dmrAesDiagPattern(uint16_t *b49);             /* DIAGNOSTIC: inject known params, returns 1 */
#endif
#ifdef DMR_AES_DIAG_ENCPAT
int  dmrAesDiagConstPattern(uint16_t *b49);        /* DIAGNOSTIC: constant known plaintext (then encrypted) */
#endif
#ifdef DMR_AES_DIAG_RX
void dmrAesDiagRxMark(uint8_t type);               /* DIAGNOSTIC: log an RX event (3=LCRESET 4=RXEND) */
void dmrAesDiagLateEntry(uint8_t slotState, uint8_t gatePassed); /* DIAGNOSTIC: chip late-entry int (reg0x82 b4) fired */
void dmrAesResetRxDiag(void);                      /* DIAGNOSTIC: clear the RX event ring */
int  dmrAesGetRxDiag(uint8_t *out, int max);       /* DIAGNOSTIC: snapshot the RX event ring */
void dmrAesDiagCapArm(void);                       /* DIAGNOSTIC: arm one-superframe raw-burst capture */
int  dmrAesGetCapData(uint8_t *out, int max);      /* DIAGNOSTIC: dump the captured raw bursts */
#endif
#endif
