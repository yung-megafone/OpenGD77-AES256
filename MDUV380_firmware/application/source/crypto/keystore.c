/* keystore.c — OpenTYT key store. See keystore.h for the layout and the guarantees. */
#include "crypto/keystore.h"
#include <stddef.h>
#include <string.h>

#define KS_RAM __attribute__((section(".aes_ccmram")))   /* CCM; not zeroed at boot: ks_init sets all of it */

#define KS_MAGIC          "OTKS"
#define KS_VERSION        1
#define KS_HDR_BYTES      64
#define KS_REC_BYTES      48
#define KS_IMAGE_BYTES    (KS_HDR_BYTES + KS_MAX_RECORDS * KS_REC_BYTES)   /* 3136, then the CRC */
#define KS_PAGE           256
/* The CRC trailer is appended to the last, partly filled page: it must fit there. */
_Static_assert((KS_IMAGE_BYTES % KS_PAGE) + 4 <= KS_PAGE, "CRC trailer must fit in the last page");
_Static_assert(KS_IMAGE_BYTES + 4 <= KS_SECTOR_BYTES, "image must fit in one sector");

/* header offsets */
#define H_MAGIC    0
#define H_VERSION  4
#define H_RECSIZE  5
#define H_RECCNT   6
#define H_TXREC    7
#define H_SEQ      8    /* uint32 LE */
#define H_KCV      12   /* 8 bytes: proves the KEK that wrapped the keys */

/* record offsets */
#define R_KIND     0
#define R_KEYID    1
#define R_FLAGS    2
#define R_LEN      3
#define R_GEN      4
#define R_NAME     5
#define R_KEY      16

static ks_meta_t s_meta[KS_MAX_RECORDS + 1] KS_RAM;   /* [0] unused */
static uint8_t   s_kek[32] KS_RAM;
static uint8_t   s_kcv[8] KS_RAM;
static uint8_t   s_txRec KS_RAM;
static uint32_t  s_seq KS_RAM;
static int8_t    s_active KS_RAM;        /* 0 or 1: sector holding the image in force, -1 = none */
static uint8_t   s_state KS_RAM;
static uint8_t   s_page[KS_PAGE] KS_RAM; /* page writer buffer */
static uint16_t  s_pagePos KS_RAM;
static uint32_t  s_pageAddr KS_RAM;
static uint32_t  s_crc KS_RAM;
static int       s_writeOk KS_RAM;

static uint32_t sectorAddr(int s) { return KS_FLASH_BASE + (uint32_t)s * KS_SECTOR_BYTES; }
static uint32_t recAddr(int s, uint8_t rec) { return sectorAddr(s) + KS_HDR_BYTES + (uint32_t)(rec - 1) * KS_REC_BYTES; }

static uint32_t crc32Update(uint32_t crc, const uint8_t *p, size_t n)
{
	while (n--)
	{
		crc ^= *p++;
		for (int k = 0; k < 8; k++) { crc = (crc >> 1) ^ (0xEDB88320u & (0u - (crc & 1u))); }
	}
	return crc;
}

static void wipe(void *p, size_t n)
{
	volatile uint8_t *v = (volatile uint8_t *)p;
	while (n--) { *v++ = 0; }
}

uint8_t ks_kind_key_len(uint8_t kind)
{
	switch (kind)
	{
		case KS_KIND_AES256:  return 32;
		case KS_KIND_ARC4:    return 5;
		case KS_KIND_TYT_EP:  return 16;
		case KS_KIND_TYT_BP:  return 2;
		case KS_KIND_AES128:  return 16;
		case KS_KIND_MOTO_BP: return 2;
		default:              return 0;
	}
}

static int kindValid(uint8_t kind) { return (kind > KS_KIND_NONE) && (kind < KS_KIND_COUNT); }

/* ---- key-encryption key from the chip ID ------------------------------------------------------- */

/* Fixed derivation constant: the same in every OpenTYT build, so a radio reads its own store after any
 * reflash. The secret part is the chip ID, which never leaves the radio except through a debugger. */
static const uint8_t s_kdfKey[32] = {
	0x4f,0x70,0x65,0x6e,0x54,0x59,0x54,0x2d, 0x6b,0x65,0x79,0x73,0x74,0x6f,0x72,0x65,
	0x9e,0x37,0x79,0xb9,0x7f,0x4a,0x7c,0x15, 0xf3,0x9c,0xc0,0x60,0x5c,0xed,0xc8,0x34 };

static void deriveKek(void)
{
	uint8_t uid[12];
	uint8_t blk[16];
	ks_port_uid(uid);
	for (int i = 0; i < 2; i++)
	{
		memcpy(blk, uid, 12);
		blk[12] = 'K'; blk[13] = 'E'; blk[14] = 'K'; blk[15] = (uint8_t)i;
		ks_port_aes256_encrypt(s_kdfKey, blk);
		memcpy(s_kek + 16 * i, blk, 16);
	}
	memset(blk, 'C', sizeof blk);              /* key check value: E_kek("CCCC...") */
	ks_port_aes256_encrypt(s_kek, blk);
	memcpy(s_kcv, blk, 8);
	wipe(uid, sizeof uid);
	wipe(blk, sizeof blk);
}

/* XOR key[0..31] with AES-256-CTR(kek) for this record and generation (wrap and unwrap are the same). */
static void wrapKey(uint8_t rec, uint8_t gen, uint8_t key[KS_KEY_MAX])
{
	uint8_t blk[16];
	for (int j = 0; j < 2; j++)
	{
		memset(blk, 0, sizeof blk);
		blk[0] = 'O'; blk[1] = 'T'; blk[2] = 'K'; blk[3] = 'S';
		blk[4] = rec; blk[5] = gen; blk[6] = (uint8_t)j;
		ks_port_aes256_encrypt(s_kek, blk);
		for (int i = 0; i < 16; i++) { key[16 * j + i] ^= blk[i]; }
	}
	wipe(blk, sizeof blk);
}

/* ---- reading ----------------------------------------------------------------------------------- */

/* A sector holds a valid image: magic, version, geometry and CRC. Returns its sequence number in *seq. */
static int sectorValid(int s, uint32_t *seq, uint8_t hdr[KS_HDR_BYTES])
{
	uint8_t buf[KS_PAGE];
	uint32_t crc = 0xFFFFFFFFu;
	uint32_t stored;
	if (!ks_port_read(sectorAddr(s), hdr, KS_HDR_BYTES)) { return 0; }
	if ((memcmp(hdr + H_MAGIC, KS_MAGIC, 4) != 0) || (hdr[H_VERSION] != KS_VERSION) ||
		(hdr[H_RECSIZE] != KS_REC_BYTES) || (hdr[H_RECCNT] != KS_MAX_RECORDS))
	{
		return 0;
	}
	for (uint32_t off = 0; off < KS_IMAGE_BYTES; off += KS_PAGE)
	{
		int n = (KS_IMAGE_BYTES - off < KS_PAGE) ? (int)(KS_IMAGE_BYTES - off) : KS_PAGE;
		if (!ks_port_read(sectorAddr(s) + off, buf, n)) { return 0; }
		crc = crc32Update(crc, buf, (size_t)n);
	}
	if (!ks_port_read(sectorAddr(s) + KS_IMAGE_BYTES, (uint8_t *)buf, 4)) { return 0; }
	stored = (uint32_t)buf[0] | ((uint32_t)buf[1] << 8) | ((uint32_t)buf[2] << 16) | ((uint32_t)buf[3] << 24);
	if (stored != ~crc) { return 0; }
	*seq = (uint32_t)hdr[H_SEQ] | ((uint32_t)hdr[H_SEQ + 1] << 8) | ((uint32_t)hdr[H_SEQ + 2] << 16) |
	       ((uint32_t)hdr[H_SEQ + 3] << 24);
	return 1;
}

static void loadMeta(int s)
{
	uint8_t r[R_KEY];
	for (uint8_t rec = 1; rec <= KS_MAX_RECORDS; rec++)
	{
		ks_meta_t *m = &s_meta[rec];
		memset(m, 0, sizeof *m);
		if (!ks_port_read(recAddr(s, rec), r, R_KEY)) { continue; }
		if (!kindValid(r[R_KIND]) || (r[R_LEN] == 0) || (r[R_LEN] > KS_KEY_MAX)) { continue; }
		m->kind  = r[R_KIND];
		m->keyId = r[R_KEYID];
		m->flags = r[R_FLAGS];
		m->len   = r[R_LEN];
	}
}

int ks_init(void)
{
	uint8_t  hdr[2][KS_HDR_BYTES];
	uint32_t seq[2] = { 0, 0 };
	int      ok[2];

	memset(s_meta, 0, sizeof s_meta);
	s_txRec  = 0;
	s_seq    = 0;
	s_active = -1;
	deriveKek();

	ok[0] = sectorValid(0, &seq[0], hdr[0]);
	ok[1] = sectorValid(1, &seq[1], hdr[1]);
	if (ok[0] && ok[1]) { s_active = ((int32_t)(seq[1] - seq[0]) > 0) ? 1 : 0; }
	else if (ok[0])     { s_active = 0; }
	else if (ok[1])     { s_active = 1; }

	if (s_active < 0)
	{
		s_state = KS_INIT_EMPTY;
		return s_state;
	}
	s_seq = seq[(int)s_active];
	if (memcmp(hdr[(int)s_active] + H_KCV, s_kcv, 8) != 0)
	{
		/* Wrapped under another chip ID (the flash chip moved, or a backup from another radio was
		 * restored): nothing in it can be unwrapped. Treat it as empty; the next write starts afresh. */
		s_state = KS_INIT_FOREIGN;
		return s_state;
	}
	s_txRec = hdr[(int)s_active][H_TXREC];
	if (s_txRec > KS_MAX_RECORDS) { s_txRec = 0; }
	loadMeta(s_active);
	s_state = KS_INIT_LOADED;
	return s_state;
}

int ks_state(void) { return s_state; }

const ks_meta_t *ks_meta(uint8_t rec)
{
	return ((rec >= 1) && (rec <= KS_MAX_RECORDS)) ? &s_meta[rec] : NULL;
}

uint8_t ks_tx_record(void) { return s_txRec; }

uint8_t ks_find(uint8_t kind, uint8_t keyId)
{
	for (uint8_t rec = 1; rec <= KS_MAX_RECORDS; rec++)
	{
		if ((s_meta[rec].kind == kind) && (s_meta[rec].keyId == keyId)) { return rec; }
	}
	return 0;
}

int ks_info(uint8_t rec, ks_info_t *out)
{
	uint8_t r[R_KEY];
	memset(out, 0, sizeof *out);
	if ((rec < 1) || (rec > KS_MAX_RECORDS) || (s_meta[rec].kind == KS_KIND_NONE) || (s_active < 0)) { return 0; }
	out->meta = s_meta[rec];
	if (ks_port_read(recAddr(s_active, rec), r, R_KEY))
	{
		for (int i = 0; i < KS_NAME_LEN; i++)
		{
			char c = (char)r[R_NAME + i];
			out->name[i] = ((c >= 0x20) && (c < 0x7F)) ? c : 0;
			if (c == 0) { break; }
		}
	}
	return 1;
}

int ks_read_key(uint8_t rec, uint8_t key[KS_KEY_MAX])
{
	uint8_t r[KS_REC_BYTES];
	memset(key, 0, KS_KEY_MAX);
	if ((rec < 1) || (rec > KS_MAX_RECORDS) || (s_meta[rec].kind == KS_KIND_NONE) || (s_active < 0)) { return 0; }
	if (!ks_port_read(recAddr(s_active, rec), r, KS_REC_BYTES)) { return 0; }
	memcpy(key, r + R_KEY, KS_KEY_MAX);
	wrapKey(rec, r[R_GEN], key);
	memset(key + s_meta[rec].len, 0, KS_KEY_MAX - s_meta[rec].len);
	wipe(r, sizeof r);
	return s_meta[rec].len;
}

/* ---- writing ----------------------------------------------------------------------------------- */

static void pageAppend(const uint8_t *p, size_t n)
{
	s_crc = crc32Update(s_crc, p, n);
	while (n)
	{
		size_t k = KS_PAGE - s_pagePos;
		if (k > n) { k = n; }
		memcpy(s_page + s_pagePos, p, k);
		s_pagePos = (uint16_t)(s_pagePos + k);
		p += k;
		n -= k;
		if (s_pagePos == KS_PAGE)
		{
			if (!ks_port_program_page(s_pageAddr, s_page)) { s_writeOk = 0; }
			s_pageAddr += KS_PAGE;
			s_pagePos = 0;
		}
	}
}

static void pageFlush(void)
{
	if (s_pagePos)
	{
		memset(s_page + s_pagePos, 0xFF, KS_PAGE - s_pagePos);
		if (!ks_port_program_page(s_pageAddr, s_page)) { s_writeOk = 0; }
		s_pageAddr += KS_PAGE;
		s_pagePos = 0;
	}
	wipe(s_page, sizeof s_page);
}

int ks_write_batch(ks_source_fn src, void *ctx, int txRecord)
{
	uint8_t   hdr[KS_HDR_BYTES];
	uint8_t   r[KS_REC_BYTES];
	uint8_t   key[KS_KEY_MAX];
	ks_info_t info;
	int       target = (s_active == 0) ? 1 : 0;
	int       copyOld = (s_active >= 0) && (s_state == KS_INIT_LOADED);
	uint8_t   newTx = (txRecord < 0) ? s_txRec : (uint8_t)txRecord;
	uint32_t  newSeq = s_seq + 1;
	uint32_t  seqChk;

	if (newTx > KS_MAX_RECORDS) { return 0; }
	if (!ks_port_erase_sector(sectorAddr(target))) { return 0; }

	s_writeOk  = 1;
	s_crc      = 0xFFFFFFFFu;
	s_pagePos  = 0;
	s_pageAddr = sectorAddr(target);

	memset(hdr, 0xFF, sizeof hdr);
	memcpy(hdr + H_MAGIC, KS_MAGIC, 4);
	hdr[H_VERSION] = KS_VERSION;
	hdr[H_RECSIZE] = KS_REC_BYTES;
	hdr[H_RECCNT]  = KS_MAX_RECORDS;
	hdr[H_TXREC]   = newTx;
	hdr[H_SEQ]     = (uint8_t)newSeq;
	hdr[H_SEQ + 1] = (uint8_t)(newSeq >> 8);
	hdr[H_SEQ + 2] = (uint8_t)(newSeq >> 16);
	hdr[H_SEQ + 3] = (uint8_t)(newSeq >> 24);
	memcpy(hdr + H_KCV, s_kcv, 8);
	pageAppend(hdr, sizeof hdr);

	for (uint8_t rec = 1; rec <= KS_MAX_RECORDS; rec++)
	{
		int what = 0;
		uint8_t oldGen = 0;
		memset(r, 0xFF, sizeof r);
		if (copyOld && (s_meta[rec].kind != KS_KIND_NONE))
		{
			if (!ks_port_read(recAddr(s_active, rec), r, KS_REC_BYTES)) { s_writeOk = 0; }
			oldGen = r[R_GEN];
		}
		if (src)
		{
			memset(&info, 0, sizeof info);
			memset(key, 0, sizeof key);
			what = src(rec, &info, key, ctx);
		}
		if (what == 2)
		{
			memset(r, 0xFF, sizeof r);
		}
		else if (what == 1)
		{
			uint8_t len = ks_kind_key_len(info.meta.kind);
			if ((len == 0) || (info.meta.len != len))
			{
				s_writeOk = 0;                     /* refuse the whole batch; keep the layout intact */
				pageAppend(r, sizeof r);
				continue;
			}
			memset(r, 0, sizeof r);
			r[R_KIND]  = info.meta.kind;
			r[R_KEYID] = info.meta.keyId;
			r[R_FLAGS] = info.meta.flags;
			r[R_LEN]   = len;
			r[R_GEN]   = (uint8_t)(oldGen + 1);
			for (int i = 0; (i < KS_NAME_LEN) && info.name[i]; i++) { r[R_NAME + i] = (uint8_t)info.name[i]; }
			memcpy(r + R_KEY, key, KS_KEY_MAX);
			wrapKey(rec, r[R_GEN], r + R_KEY);
		}
		pageAppend(r, sizeof r);
	}
	wipe(key, sizeof key);
	wipe(&info, sizeof info);
	wipe(r, sizeof r);

	{
		uint32_t c = ~s_crc;
		uint8_t  t[4] = { (uint8_t)c, (uint8_t)(c >> 8), (uint8_t)(c >> 16), (uint8_t)(c >> 24) };
		s_page[s_pagePos++] = t[0];   /* the CRC is not itself part of the CRC: append it raw */
		s_page[s_pagePos++] = t[1];
		s_page[s_pagePos++] = t[2];
		s_page[s_pagePos++] = t[3];
	}
	pageFlush();

	/* Only an image that reads back whole replaces the one in force. */
	if (!s_writeOk || !sectorValid(target, &seqChk, hdr) || (seqChk != newSeq)) { return 0; }
	s_active = (int8_t)target;
	s_seq    = newSeq;
	s_txRec  = newTx;
	s_state  = KS_INIT_LOADED;
	loadMeta(target);
	return 1;
}

/* ---- single-record helpers -------------------------------------------------------------------- */

typedef struct
{
	uint8_t          rec;
	const ks_info_t *info;
	const uint8_t   *key;   /* NULL: keep the stored key (metadata change only) */
	int              del;
} oneCtx_t;

static int oneSource(uint8_t rec, ks_info_t *info, uint8_t key[KS_KEY_MAX], void *ctx)
{
	oneCtx_t *c = (oneCtx_t *)ctx;
	if (rec != c->rec) { return 0; }
	if (c->del) { return 2; }
	*info = *c->info;
	if (c->key) { memcpy(key, c->key, c->info->meta.len); }
	else if (ks_read_key(rec, key) != c->info->meta.len) { return 0; }   /* nothing to keep: leave as is */
	return 1;
}

int ks_put(uint8_t rec, const ks_info_t *info, const uint8_t *key)
{
	oneCtx_t c = { rec, info, key, 0 };
	if ((rec < 1) || (rec > KS_MAX_RECORDS) || !kindValid(info->meta.kind) ||
		(info->meta.len != ks_kind_key_len(info->meta.kind)))
	{
		return 0;
	}
	if (!key && (s_meta[rec].kind != info->meta.kind)) { return 0; }   /* a kind change needs a key */
	return ks_write_batch(oneSource, &c, -1);
}

int ks_delete(uint8_t rec)
{
	oneCtx_t c = { rec, NULL, NULL, 1 };
	if ((rec < 1) || (rec > KS_MAX_RECORDS)) { return 0; }
	if (s_meta[rec].kind == KS_KIND_NONE) { return 1; }
	return ks_write_batch(oneSource, &c, (s_txRec == rec) ? 0 : -1);
}

int ks_set_tx_record(uint8_t rec)
{
	if (rec > KS_MAX_RECORDS) { return 0; }
	if ((s_state == KS_INIT_LOADED) && (rec == s_txRec)) { return 1; }
	return ks_write_batch(NULL, NULL, rec);
}

int ks_wipe_all(void)
{
	int ok = ks_port_erase_sector(sectorAddr(0));
	ok &= ks_port_erase_sector(sectorAddr(1));
	memset(s_meta, 0, sizeof s_meta);
	s_txRec  = 0;
	s_active = -1;
	s_state  = KS_INIT_EMPTY;
	return ok;
}
