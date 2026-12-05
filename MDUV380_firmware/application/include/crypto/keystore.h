/* keystore.h — OpenTYT key store: up to 64 typed key records in SPI flash.
 *
 * Layout. Two 4 KB SPI-flash sectors (KS_FLASH_BASE and the next one) hold alternate copies of one image:
 *   header (64 B): "OTKS", version, record size, record count, TX record, sequence number, KEK check
 *   64 records (48 B each), record r (1..64) at 64 + 48 * (r - 1):
 *     [0] kind (KS_KIND_*; 0 or 0xFF = empty)   [1] on-air key ID   [2] flags   [3] key length
 *     [4] generation (changes with every new key)   [5..15] name (11 chars, NUL-padded)
 *     [16..47] key, wrapped (below)
 *   CRC-32 of everything before it.
 * A write builds the whole new image in the OTHER sector with sequence + 1, then reads it back; only a
 * complete image with a good CRC is ever used, so a power cut mid-write leaves the previous one in force.
 *
 * Wrapping (protection level "b"). Key bytes are XORed with AES-256-CTR under a key-encryption key
 * derived from the STM32's 96-bit unique ID, with the record number and generation in the counter block.
 * A flash dump (or a codeplug backup) is unreadable without that radio's chip ID. This is obscurity, not
 * secrecy: whoever has the dump and the chip ID can unwrap it.
 *
 * Threading: everything here reads or writes SPI flash, so call it from thread context only (the UI, USB
 * and boot), never from an ISR. ks_meta() and ks_find() read RAM only.
 */
#ifndef KEYSTORE_H
#define KEYSTORE_H
#include <stdint.h>

#ifndef KS_FLASH_BASE
#define KS_FLASH_BASE      0xDFE000u     /* two sectors just below the 16 MB chip's GPS-log area (14 MB) */
#endif
#define KS_SECTOR_BYTES    4096u
#define KS_MAX_RECORDS     64            /* record numbers 1..64; 0 means "none" everywhere */
#define KS_NAME_LEN        11
#define KS_KEY_MAX         32

enum
{
	KS_KIND_NONE    = 0,
	KS_KIND_AES256  = 1,
	KS_KIND_ARC4    = 2,   /* Motorola Enhanced Privacy / DMRA ARC4, 5-byte key */
	KS_KIND_TYT_EP  = 3,   /* TYT "Enhanced" scrambling, 16-byte key */
	KS_KIND_TYT_BP  = 4,   /* TYT Basic Privacy, 2-byte key */
	KS_KIND_AES128  = 5,   /* reserved */
	KS_KIND_MOTO_BP = 6,   /* reserved */
	KS_KIND_COUNT
};

/* flags */
#define KS_FLAG_STYLE_MASK 0x03u   /* wire key-ID style (DMR_KEYID_STYLE_*) the key was entered with */

typedef struct
{
	uint8_t kind;      /* KS_KIND_* (KS_KIND_NONE: empty) */
	uint8_t keyId;     /* on-air key ID, 0..255 */
	uint8_t flags;
	uint8_t len;       /* key bytes */
} ks_meta_t;

typedef struct
{
	ks_meta_t meta;
	char      name[KS_NAME_LEN + 1];
} ks_info_t;

/* ks_init() results */
enum
{
	KS_INIT_LOADED  = 0,   /* a valid image was found */
	KS_INIT_EMPTY   = 1,   /* no valid image (first boot, or both copies damaged) */
	KS_INIT_FOREIGN = 2,   /* a valid image wrapped under another chip ID: its keys cannot be read */
};

/* Supplies the records of a batch write (ks_write_batch): return 1 and fill *info / key[] (info->meta.len
 * bytes) to (re)write record rec, 2 to empty it, 0 to keep whatever it holds now. */
typedef int (*ks_source_fn)(uint8_t rec, ks_info_t *info, uint8_t key[KS_KEY_MAX], void *ctx);

int  ks_init(void);                                       /* load from flash; KS_INIT_* */
int  ks_state(void);                                      /* the last ks_init() result */
uint8_t ks_kind_key_len(uint8_t kind);                    /* key bytes for a kind, 0 if unknown */

const ks_meta_t *ks_meta(uint8_t rec);                    /* RAM; NULL if rec is out of range */
int  ks_info(uint8_t rec, ks_info_t *out);                /* 1 if the record holds a key */
int  ks_read_key(uint8_t rec, uint8_t key[KS_KEY_MAX]);   /* unwrapped key bytes; returns the length, 0 if none */
uint8_t ks_find(uint8_t kind, uint8_t keyId);             /* first record with this kind and key ID, 0 if none */
uint8_t ks_tx_record(void);                               /* the global TX key record, 0 = encrypted TX off */

int  ks_put(uint8_t rec, const ks_info_t *info, const uint8_t *key);   /* key NULL: keep the stored key */
int  ks_delete(uint8_t rec);
int  ks_set_tx_record(uint8_t rec);
int  ks_write_batch(ks_source_fn src, void *ctx, int txRecord);       /* txRecord < 0: keep */
int  ks_wipe_all(void);                                   /* erase both sectors and forget every key */

/* Port: provided by keystore_port.c on the radio, by the test harness on the host. */
int  ks_port_read(uint32_t addr, uint8_t *buf, int n);
int  ks_port_erase_sector(uint32_t addr);
int  ks_port_program_page(uint32_t addr, const uint8_t page[256]);
void ks_port_uid(uint8_t uid[12]);
void ks_port_aes256_encrypt(const uint8_t key[32], uint8_t block[16]);

#endif
