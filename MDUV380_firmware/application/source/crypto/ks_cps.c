/* ks_cps.c — the key store over the CPS USB link. The command set is described in ks_cps.h. */
#include "crypto/ks_cps.h"
#include "crypto/keystore.h"
#include "crypto/dmr_aes_hook.h"
#include <string.h>

/* entry offsets (PUT: 48 bytes; LIST: the first 16, then the check) */
#define E_REC    0
#define E_KIND   1
#define E_KEYID  2
#define E_FLAGS  3
#define E_LEN    4
#define E_NAME   5
#define E_KEY    16

int ksCpsRequestLength(const uint8_t *req, int have)
{
	if ((have >= 3) && (req[0] == 'C') && (req[1] == KS_CPS_PUT) && (req[2] >= 1) && (req[2] <= KS_CPS_PUT_MAX))
	{
		return 4 + KS_CPS_ENTRY * req[2];
	}
	return 0;
}

static int kindKnown(uint8_t kind)
{
	return (kind == KS_KIND_AES256) || (kind == KS_KIND_ARC4) || (kind == KS_KIND_TYT_EP) || (kind == KS_KIND_TYT_BP);
}

/* ---- PUT ------------------------------------------------------------------------------------------ */

typedef struct
{
	const uint8_t *entries;
	uint8_t        n;
} putCtx_t;

static const uint8_t *entryFor(const putCtx_t *c, uint8_t rec)
{
	for (int i = 0; i < c->n; i++)
	{
		if (c->entries[KS_CPS_ENTRY * i + E_REC] == rec) { return c->entries + KS_CPS_ENTRY * i; }
	}
	return NULL;
}

static int putSource(uint8_t rec, ks_info_t *info, uint8_t key[KS_KEY_MAX], void *vctx)
{
	const uint8_t *e = entryFor((const putCtx_t *)vctx, rec);
	if (!e) { return 0; }
	if (e[E_KIND] == KS_KIND_NONE) { return 2; }
	info->meta.kind  = e[E_KIND];
	info->meta.keyId = e[E_KEYID];
	info->meta.flags = (uint8_t)(e[E_FLAGS] & KS_FLAG_STYLE_MASK);
	info->meta.len   = ks_kind_key_len(e[E_KIND]);
	for (int i = 0; i < KS_NAME_LEN; i++)
	{
		char ch = (char)e[E_NAME + i];
		if (ch == 0) { break; }
		info->name[i] = ((ch >= 0x20) && (ch < 0x7F)) ? ch : '?';
	}
	if (e[E_LEN] == 0)
	{
		if (ks_read_key(rec, key) != info->meta.len) { return 0; }   /* checked before: cannot happen */
	}
	else
	{
		memcpy(key, e + E_KEY, info->meta.len);
	}
	return 1;
}

/* Check every entry before anything is written. Returns KS_CPS_* and the failing entry in *bad. */
static int putCheck(const putCtx_t *c, int tx, int *bad)
{
	for (int i = 0; i < c->n; i++)
	{
		const uint8_t *e = c->entries + KS_CPS_ENTRY * i;
		uint8_t rec = e[E_REC], kind = e[E_KIND], len = e[E_LEN];
		*bad = i;
		if ((rec < 1) || (rec > KS_MAX_RECORDS) || (entryFor(c, rec) != e)) { return KS_CPS_BAD_RECORD; }
		if (kind == KS_KIND_NONE) { continue; }
		if (!kindKnown(kind)) { return KS_CPS_BAD_KIND; }
		if (len == 0)
		{
			if (ks_meta(rec)->kind != kind) { return KS_CPS_NOTHING_TO_KEEP; }
			continue;
		}
		if (len != ks_kind_key_len(kind)) { return KS_CPS_BAD_LEN; }
		if ((kind == KS_KIND_TYT_BP) && (e[E_KEY] == 0) && (e[E_KEY + 1] == 0)) { return KS_CPS_WEAK_KEY; }
	}
	*bad = 0xFF;
	if (tx >= 0)
	{
		const uint8_t *e;
		if (tx > KS_MAX_RECORDS) { return KS_CPS_BAD_TX; }
		/* the TX record must hold a key once this batch is applied */
		if ((tx != 0) && ((e = entryFor(c, (uint8_t)tx)) ? (e[E_KIND] == KS_KIND_NONE) : (ks_meta((uint8_t)tx)->kind == KS_KIND_NONE)))
		{
			return KS_CPS_BAD_TX;
		}
	}
	return KS_CPS_OK;
}

static int cmdPut(const uint8_t *req, uint8_t *reply)
{
	putCtx_t c = { req + 4, req[2] };
	int tx = (req[3] == 0xFF) ? -1 : req[3];
	int bad = 0xFF;
	int st;

	reply[0] = KS_CPS_PUT;
	if ((c.n > KS_CPS_PUT_MAX) || ((c.n == 0) && (tx < 0)))   /* n = 0: set the TX record only */
	{
		st = KS_CPS_BAD_REQUEST;
	}
	else
	{
		dmrAesKeysState();                              /* open the store (and import) before ks_meta() */
		st = putCheck(&c, tx, &bad);
		if (st == KS_CPS_OK)
		{
			/* emptying the TX record turns encrypted TX off, as deleting it on the radio does */
			if (tx < 0)
			{
				const uint8_t *e = entryFor(&c, ks_tx_record());
				if (e && (e[E_KIND] == KS_KIND_NONE)) { tx = 0; }
			}
			if (!dmrAesKeysBatch(putSource, &c, tx)) { st = KS_CPS_WRITE_FAILED; }
		}
	}
	reply[1] = (uint8_t)st;
	reply[2] = (uint8_t)bad;
	return 3;
}

/* ---- the rest ------------------------------------------------------------------------------------- */

static int cmdInfo(uint8_t *reply)
{
	int used = 0;
	reply[0] = KS_CPS_INFO;
	reply[1] = KS_CPS_VERSION;
	reply[2] = (uint8_t)dmrAesKeysState();
	for (uint8_t rec = 1; rec <= KS_MAX_RECORDS; rec++) { used += (ks_meta(rec)->kind != KS_KIND_NONE); }
	reply[3] = KS_MAX_RECORDS;
	reply[4] = ks_tx_record();
	reply[5] = (uint8_t)used;
	reply[6] = KS_NAME_LEN;
#if DMR_KEY_VIEW
	reply[7] = 1;
#else
	reply[7] = 0;
#endif
	return 8;
}

static int cmdList(const uint8_t *req, uint8_t *reply, int replyMax)
{
	int first = req[2], count = req[3], n = 0;
	reply[0] = KS_CPS_LIST;
	dmrAesKeysState();
	if (first < 1) { first = 1; }
	for (int rec = first; (rec <= KS_MAX_RECORDS) && (n < count) && (2 + KS_CPS_LIST_ENTRY * (n + 1) <= replyMax); rec++, n++)
	{
		uint8_t  *o = reply + 2 + KS_CPS_LIST_ENTRY * n;
		ks_info_t info;
		uint8_t   chk[7];
		memset(o, 0, KS_CPS_LIST_ENTRY);
		o[E_REC] = (uint8_t)rec;
		if (dmrAesKeyInfo((uint8_t)rec, &info))
		{
			o[E_KIND]  = info.meta.kind;
			o[E_KEYID] = info.meta.keyId;
			o[E_FLAGS] = info.meta.flags;
			o[E_LEN]   = info.meta.len;
			memcpy(o + E_NAME, info.name, KS_NAME_LEN);
			dmrAesKeyCheck((uint8_t)rec, chk);        /* chk[1..2]: the check of the stored key */
			o[16] = chk[1];
			o[17] = chk[2];
		}
	}
	reply[1] = (uint8_t)n;
	return 2 + KS_CPS_LIST_ENTRY * n;
}

static int cmdReadKey(const uint8_t *req, uint8_t *reply)
{
#if DMR_KEY_VIEW
	uint8_t key[KS_KEY_MAX];
	int kind = dmrAesViewKey(req[2], key);
	reply[0] = KS_CPS_READKEY;
	reply[1] = (uint8_t)kind;
	reply[2] = kind ? ks_kind_key_len((uint8_t)kind) : 0;
	memcpy(reply + 3, key, KS_KEY_MAX);
	memset(key, 0, sizeof key);
	return 3 + KS_KEY_MAX;
#else
	(void)req;
	reply[0] = '-';
	return 1;
#endif
}

static int cmdWipe(const uint8_t *req, uint8_t *reply)
{
	reply[0] = KS_CPS_WIPE;
	if (memcmp(req + 2, "WIPE", 4) != 0)  { reply[1] = KS_CPS_BAD_REQUEST; }
	else                                  { reply[1] = dmrAesKeysWipe() ? KS_CPS_OK : KS_CPS_WRITE_FAILED; }
	return 2;
}

int ksCpsCommand(const uint8_t *req, uint8_t *reply, int replyMax)
{
	if ((req[0] != 'C') || (replyMax < 3 + KS_KEY_MAX)) { return 0; }
	switch (req[1])
	{
		case KS_CPS_INFO:    return cmdInfo(reply);
		case KS_CPS_LIST:    return cmdList(req, reply, replyMax);
		case KS_CPS_PUT:     return cmdPut(req, reply);
		case KS_CPS_READKEY: return cmdReadKey(req, reply);
		case KS_CPS_WIPE:    return cmdWipe(req, reply);
		default:             return 0;
	}
}
