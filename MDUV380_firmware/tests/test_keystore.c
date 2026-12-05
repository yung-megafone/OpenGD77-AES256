/* Host test: the OpenTYT key store (keystore.c) against a fake SPI flash that can lose power mid-write.
 *
 *   gcc -O2 -Wall -Iapplication/include -o /tmp/test_keystore tests/test_keystore.c \
 *       application/source/crypto/keystore.c application/source/crypto/dmr_aes.c && /tmp/test_keystore
 */
#include "crypto/keystore.h"
#include "crypto/dmr_aes.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* ---- fake flash: the store's two sectors only ---- */
#define FAKE_BYTES (2 * KS_SECTOR_BYTES)
static uint8_t s_flash[FAKE_BYTES];
static uint8_t s_uid[12] = { 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12 };
static long    s_ops;            /* erase/program operations so far */
static long    s_cutAt = -1;     /* operation index at which power fails (-1: never) */
static int     s_dead;           /* power is off: every later operation does nothing */

static int inRange(uint32_t a, int n) { return (a >= KS_FLASH_BASE) && (a + (uint32_t)n <= KS_FLASH_BASE + FAKE_BYTES); }

int ks_port_read(uint32_t addr, uint8_t *buf, int n)
{
	if (!inRange(addr, n)) { return 0; }
	memcpy(buf, s_flash + (addr - KS_FLASH_BASE), (size_t)n);
	return 1;
}
static int powerFails(void)
{
	if (s_dead) { return 1; }
	if (s_ops++ == s_cutAt) { s_dead = 1; return 2; }   /* 2: this operation is cut half way */
	return 0;
}
int ks_port_erase_sector(uint32_t addr)
{
	int f = powerFails();
	if (!inRange(addr, KS_SECTOR_BYTES) || f == 1) { return 0; }
	memset(s_flash + (addr - KS_FLASH_BASE), 0xFF, f ? KS_SECTOR_BYTES / 2 : KS_SECTOR_BYTES);
	return !f;
}
int ks_port_program_page(uint32_t addr, const uint8_t page[256])
{
	int f = powerFails();
	if (!inRange(addr, 256) || f == 1) { return 0; }
	for (int i = 0; i < (f ? 128 : 256); i++) { s_flash[addr - KS_FLASH_BASE + i] &= page[i]; }   /* NOR: 1 -> 0 only */
	return !f;
}
void ks_port_uid(uint8_t uid[12]) { memcpy(uid, s_uid, 12); }
void ks_port_aes256_encrypt(const uint8_t key[32], uint8_t block[16]) { aes256_ecb_encrypt(key, block); }

/* ---- helpers ---- */
static int fails;
#define CHECK(cond, ...) do { if (!(cond)) { printf("  FAIL %s:%d: ", __FILE__, __LINE__); printf(__VA_ARGS__); printf("\n"); fails++; } } while (0)

static void powerOn(void) { s_dead = 0; s_cutAt = -1; }

static ks_info_t mkInfo(uint8_t kind, uint8_t keyId, const char *name)
{
	ks_info_t i;
	memset(&i, 0, sizeof i);
	i.meta.kind = kind;
	i.meta.keyId = keyId;
	i.meta.len = ks_kind_key_len(kind);
	snprintf(i.name, sizeof i.name, "%s", name);
	return i;
}

static void mkKey(uint8_t *k, uint8_t seed, int n)
{
	for (int i = 0; i < n; i++) { k[i] = (uint8_t)(seed * 31 + i * 7 + 1); }
}

static int keyIs(uint8_t rec, const uint8_t *want, int n)
{
	uint8_t k[KS_KEY_MAX];
	return (ks_read_key(rec, k) == n) && (memcmp(k, want, (size_t)n) == 0);
}

static int memFind(const uint8_t *hay, size_t hn, const uint8_t *nd, size_t nn)
{
	for (size_t i = 0; i + nn <= hn; i++) { if (memcmp(hay + i, nd, nn) == 0) { return 1; } }
	return 0;
}

int main(void)
{
	uint8_t k1[32], k2[32], k3[32];
	ks_info_t in, out;
	printf("OpenTYT key store\n");

	/* 1) blank flash */
	memset(s_flash, 0xFF, sizeof s_flash);
	CHECK(ks_init() == KS_INIT_EMPTY, "blank flash should be EMPTY");
	CHECK(ks_tx_record() == 0, "no TX record on a blank store");

	/* 2) put, persist, read back */
	mkKey(k1, 1, 32);
	in = mkInfo(KS_KIND_AES256, 0xF1, "Ops AES");
	CHECK(ks_put(1, &in, k1), "put AES");
	mkKey(k2, 2, 5);
	in = mkInfo(KS_KIND_ARC4, 200, "XPR ARC4");
	CHECK(ks_put(40, &in, k2), "put ARC4 in record 40");
	mkKey(k3, 3, 2);
	in = mkInfo(KS_KIND_TYT_BP, 0, "BP");
	CHECK(ks_put(64, &in, k3), "put TYT BP in record 64");
	CHECK(ks_set_tx_record(40), "set TX record");
	CHECK(ks_init() == KS_INIT_LOADED, "reload after writes");
	CHECK(keyIs(1, k1, 32) && keyIs(40, k2, 5) && keyIs(64, k3, 2), "keys read back after reload");
	CHECK(ks_tx_record() == 40, "TX record persists");
	CHECK(ks_info(40, &out) && strcmp(out.name, "XPR ARC4") == 0 && out.meta.keyId == 200, "name and key ID persist");
	CHECK(ks_find(KS_KIND_ARC4, 200) == 40 && ks_find(KS_KIND_AES256, 200) == 0, "find by kind + key ID");
	CHECK(!ks_info(2, &out), "untouched record is empty");
	printf("  PASS put / reload / find / names / TX record\n");

	/* 3) keys are wrapped: no plaintext key bytes in flash */
	CHECK(!memFind(s_flash, sizeof s_flash, k1, 8) && !memFind(s_flash, sizeof s_flash, k2, 5), "plaintext key in flash");
	printf("  PASS keys are not stored in the clear\n");

	/* 4) metadata-only change keeps the key; a re-put changes the wrapped bytes (new generation) */
	in = mkInfo(KS_KIND_AES256, 0x05, "Renamed");
	CHECK(ks_put(1, &in, NULL), "metadata change");
	CHECK(keyIs(1, k1, 32) && ks_meta(1)->keyId == 0x05, "key kept, ID changed");
	in = mkInfo(KS_KIND_TYT_EP, 1, "kind change");
	CHECK(!ks_put(1, &in, NULL), "kind change without a key must be refused");
	in = mkInfo(KS_KIND_AES256, 0x05, "x");
	in.meta.len = 7;
	CHECK(!ks_put(1, &in, k1), "wrong length must be refused");
	CHECK(keyIs(1, k1, 32), "refused write changed nothing");
	printf("  PASS metadata edits and refusals\n");

	/* 5) delete; deleting the TX record clears the TX selection */
	CHECK(ks_delete(40) && !ks_info(40, &out) && ks_tx_record() == 0, "delete clears record and TX");
	CHECK(ks_init() == KS_INIT_LOADED && !ks_info(40, &out) && keyIs(64, k3, 2), "delete persists");
	printf("  PASS delete\n");

	/* 6) another radio's chip ID: store is FOREIGN and unreadable; the next write starts afresh */
	s_uid[0] ^= 0x80;
	CHECK(ks_init() == KS_INIT_FOREIGN, "other chip ID -> FOREIGN");
	CHECK(ks_read_key(64, k1) == 0, "foreign keys unreadable");
	mkKey(k1, 9, 32);
	in = mkInfo(KS_KIND_AES256, 9, "new");
	CHECK(ks_put(9, &in, k1) && ks_init() == KS_INIT_LOADED, "write after FOREIGN");
	CHECK(keyIs(9, k1, 32) && !ks_info(64, &out), "foreign records dropped, new one kept");
	s_uid[0] ^= 0x80;
	CHECK(ks_init() == KS_INIT_FOREIGN, "original radio now sees a foreign store");
	s_uid[0] ^= 0x80;
	printf("  PASS foreign chip ID\n");

	/* 7) power cut at every erase/program step of a write: afterwards the store is either the old or the
	 *    new state, never anything else, and it still accepts writes. */
	{
		int cuts = 0, sawOld = 0, sawNew = 0;
		for (long cut = 0; ; cut++)
		{
			uint8_t oldK[32], newK[32];
			memset(s_flash, 0xFF, sizeof s_flash);
			powerOn();
			ks_init();
			mkKey(oldK, 11, 32);
			in = mkInfo(KS_KIND_AES256, 1, "old");
			ks_put(3, &in, oldK);
			ks_put(3, &in, oldK);          /* both sectors written once */
			s_ops = 0;
			s_cutAt = cut;
			mkKey(newK, 12, 32);
			in = mkInfo(KS_KIND_AES256, 2, "new");
			int ok = ks_put(3, &in, newK);
			if (!s_dead) { CHECK(ok, "uncut write must succeed"); break; }   /* cut index past the last op */
			cuts++;
			powerOn();
			ks_init();
			int isOld = keyIs(3, oldK, 32) && ks_meta(3)->keyId == 1;
			int isNew = keyIs(3, newK, 32) && ks_meta(3)->keyId == 2;
			CHECK(ks_state() == KS_INIT_LOADED && (isOld || isNew), "cut at op %ld left neither state", cut);
			sawOld += isOld;
			sawNew += isNew;
			mkKey(newK, 13, 32);
			CHECK(ks_put(3, &in, newK) && ks_init() == KS_INIT_LOADED && keyIs(3, newK, 32), "write after cut %ld", cut);
		}
		CHECK(cuts > 10 && sawOld > 0, "power-cut sweep too small (%d cuts)", cuts);
		printf("  PASS power cut at each of %d write steps (old state kept %d times, new %d)\n", cuts, sawOld, sawNew);
	}

	/* 8) all 64 records, every kind */
	{
		memset(s_flash, 0xFF, sizeof s_flash);
		powerOn();
		ks_init();
		static const uint8_t kinds[] = { KS_KIND_AES256, KS_KIND_ARC4, KS_KIND_TYT_EP, KS_KIND_TYT_BP };
		for (int r = 1; r <= KS_MAX_RECORDS; r++)
		{
			uint8_t kd = kinds[r % 4], k[32];
			mkKey(k, (uint8_t)r, ks_kind_key_len(kd));
			in = mkInfo(kd, (uint8_t)(r * 3), "k");
			CHECK(ks_put((uint8_t)r, &in, k), "fill record %d", r);
		}
		ks_init();
		int good = 0;
		for (int r = 1; r <= KS_MAX_RECORDS; r++)
		{
			uint8_t kd = kinds[r % 4], k[32];
			mkKey(k, (uint8_t)r, ks_kind_key_len(kd));
			good += keyIs((uint8_t)r, k, ks_kind_key_len(kd)) && ks_meta((uint8_t)r)->kind == kd;
		}
		CHECK(good == KS_MAX_RECORDS, "only %d of 64 records read back", good);
		in = mkInfo(KS_KIND_AES256, 1, "x");
		CHECK(!ks_put(0, &in, k1) && !ks_put(65, &in, k1), "record numbers outside 1..64 refused");
		printf("  PASS 64 records of every kind\n");
	}

	/* 9) wipe */
	CHECK(ks_wipe_all() && ks_init() == KS_INIT_EMPTY, "wipe leaves an empty store");
	printf("  PASS wipe\n");

	if (fails) { printf("%d FAILURE(S)\n", fails); return 1; }
	printf("ALL PASS\n");
	return 0;
}
