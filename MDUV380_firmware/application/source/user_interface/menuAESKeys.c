/*
 * menuAESKeys.c — on-radio management of the key store (crypto/keystore.h).
 *
 * A list of the 64 key records, then the global TX key. Each record holds one key: AES-256 (64 hex
 * digits), ARC4 / Motorola Enhanced Privacy (10), TYT EP (the stock TYT "Enhanced" scrambling, 32) or
 * TYT Basic Privacy (4), and the key ID it is known by on the air (0..255, editable).
 * GREEN on a record: choose the kind and type a new key, or change its key ID (or, in dev builds, view
 * the key). SK2+GREEN empties the record. Per-channel keys are set in Channel Details.
 * Key material is never displayed except by the dev-build viewer.
 *
 * Persistent menu state lives in CCM (.aes_ccmram), which is not zeroed at boot: all of it is
 * initialised on isFirstRun before use.
 *
 * LEGAL: encrypted voice is illegal on amateur bands in most jurisdictions.
 */

#include "user_interface/uiGlobals.h"
#include "user_interface/menuSystem.h"
#include "user_interface/uiLocalisation.h"
#include "user_interface/uiUtilities.h"
#include "functions/codeplug.h"
#include "functions/settings.h"
#include "crypto/dmr_aes.h"
#include "crypto/dmr_aes_hook.h"
#include "crypto/dmr_ep.h"
#include "crypto/dmr_tyt_ep.h"
#include "crypto/tyt_bp.h"
#include <string.h>


// List layout: the key records (1..KS_MAX_RECORDS) then the global TX-key row.
#define AES_NUM_KEYS        KS_MAX_RECORDS
enum
{
	AES_ITEM_GLOBAL_TX = AES_NUM_KEYS,
	AES_NUM_ITEMS
};

// Hex editor grid (160x128 colour screen). Pixel coords; tweak on hardware if needed.
#define GRID_COLS    16
#define GRID_ROWS    4
#define GRID_X0      16
#define GRID_Y0      26
#define GRID_CHARW   8     // FONT_SIZE_2 = font_8x8
#define GRID_ROWH    14

// Persistent across tick calls. In CCM (NOT auto-zeroed at boot) -> fully
// initialised on isFirstRun before anything reads it.
static struct
{
	uint8_t  txKeyId;     // working copy of the global TX record (0 = off)
	bool     dirtyTx;     // global TX selection changed (persist on exit)
	bool     choosing;    // action list active (shown after GREEN on a record)
	bool     idEditing;   // key-ID editor active
	bool     viewing;     // DEV: key viewer active (DMR_KEY_VIEW builds only)
	uint8_t  choice;      // action row: a kind (enter a new key), CH_KEYID or CH_VIEW
	bool     editing;     // hex editor active
	uint8_t  newKind;     // kind being entered: KIND_AES (64 nibbles), KIND_EP (10), KIND_TYT (32), KIND_BP (4)
	uint8_t  editLen;     // nibbles in the editor: 64, 10, 32 or 4
	uint8_t  editKeyId;   // record being edited (1..KS_MAX_RECORDS)
	int16_t  editPos;     // cursor nibble 0..63
	uint16_t idValue;     // key-ID editor value (0..255)
	bool     idTyping;    // a digit has been typed into the key-ID editor (the next one appends)
	uint8_t  nib[64];     // editor nibble buffer (cleared after save/cancel)
} s_aes DMR_AES_CCM;
// The kinds a record can hold, in action-list order (the rows CH_AES/CH_EP/CH_TYT/CH_BP below match them).
enum { KIND_AES = 0, KIND_EP = 1, KIND_TYT = 2, KIND_BP = 3 };

static bool recHasKey(uint8_t rec)
{
	return dmrAesSlotAlg(rec) != 0;
}

static uint8_t kindOfSlot(uint8_t keyId)
{
	uint8_t alg = dmrAesSlotAlg(keyId);
	return (alg == DMR_EP_ALG_ID) ? KIND_EP : ((alg == DMR_ALG_TYT_EP) ? KIND_TYT : ((alg == DMR_TYT_BP_ALG_ID) ? KIND_BP : KIND_AES));
}

static const char *kindName(uint8_t kind);

static uint8_t kindNibbles(uint8_t kind)
{
	return (kind == KIND_EP) ? (2 * DMR_EP_KEY_BYTES) : ((kind == KIND_TYT) ? (2 * DMR_TYT_EP_KEY_BYTES) :
	       ((kind == KIND_BP) ? (2 * TYT_BP_KEY_BYTES) : (2 * DMR_AES_KEY_BYTES)));
}

// A record's label: its name, unless the name is just its number (the default), then "Key n".
static void recLabel(uint8_t rec, char *out, size_t n)
{
	ks_info_t info;
	char num[4];
	snprintf(num, sizeof num, "%u", rec);
	if (dmrAesKeyInfo(rec, &info) && info.name[0] && (strcmp(info.name, num) != 0))
	{
		snprintf(out, n, "%u %s", rec, info.name);
	}
	else
	{
		snprintf(out, n, "Key %u", rec);
	}
}

// NB: persistent menu state lives in CCM (above) to spare main SRAM, and the per-tick
// exit code is a LOCAL threaded through handleEvent, not a static. (The AMBE codec does
// not hardcode its buffer addresses, see codec.h; main-RAM .bss may move.)

static void updateScreen(void);
static void handleEvent(uiEvent_t *ev, menuStatus_t *exitCode);
static void editorUpdateScreen(void);
static void editorHandleEvent(uiEvent_t *ev);
static void chooserUpdateScreen(void);
static void chooserHandleEvent(uiEvent_t *ev);
static void idUpdateScreen(void);
static void idHandleEvent(uiEvent_t *ev);
#if DMR_KEY_VIEW
static void viewUpdateScreen(void);
static void viewHandleEvent(uiEvent_t *ev);
#endif

static char hexChar(uint8_t nibble)
{
	return (nibble < 10) ? (char)('0' + nibble) : (char)('A' + nibble - 10);
}

static void applyChanges(void)
{
	if (s_aes.dirtyTx)
	{
		dmrAesSetTxKeyId(s_aes.txKeyId);
		s_aes.dirtyTx = false;
	}
}

menuStatus_t menuAESKeys(uiEvent_t *ev, bool isFirstRun)
{
	if (isFirstRun)
	{
		s_aes.choosing  = false;
		s_aes.idEditing = false;
		s_aes.viewing   = false;
		s_aes.choice    = 0;
		s_aes.editing   = false;
		s_aes.newKind   = KIND_AES;
		s_aes.editLen   = 64;
		s_aes.dirtyTx   = false;
		s_aes.editPos   = 0;
		s_aes.editKeyId = 0;
		s_aes.idValue   = 0;
		s_aes.idTyping  = false;
		memset(s_aes.nib, 0, sizeof s_aes.nib);

		s_aes.txKeyId  = dmrAesTxKeyId();

		menuDataGlobal.currentItemIndex = 0;
		menuDataGlobal.numItems = AES_NUM_ITEMS;

		updateScreen();
		return (MENU_STATUS_LIST_TYPE | MENU_STATUS_SUCCESS);
	}

	menuStatus_t exitCode = MENU_STATUS_SUCCESS;

	if (ev->hasEvent)
	{
		if (s_aes.editing)
		{
			editorHandleEvent(ev);
		}
		else if (s_aes.idEditing)
		{
			idHandleEvent(ev);
		}
		else if (s_aes.choosing)
		{
			chooserHandleEvent(ev);
		}
#if DMR_KEY_VIEW
		else if (s_aes.viewing)
		{
			viewHandleEvent(ev);
		}
#endif
		else
		{
			handleEvent(ev, &exitCode);
		}
	}
	return exitCode;
}

static const char *kindShort(uint8_t kind)
{
	return (kind == KIND_EP) ? "ARC4" : ((kind == KIND_TYT) ? "TEP" : ((kind == KIND_BP) ? "TBP" : "AES"));
}

static void updateScreen(void)
{
	char buf[24 + LANGUAGE_TEXTS_LENGTH];
	char label[20];
	char vb[16];

	displayClearBuf();
	menuDisplayTitle("Crypto Keys");

	for (int i = MENU_START_ITERATION_VALUE; i <= MENU_END_ITERATION_VALUE; i++)
	{
		int mNum = menuGetMenuOffset(AES_NUM_ITEMS, i);

		if (mNum == MENU_OFFSET_BEFORE_FIRST_ENTRY)
		{
			continue;
		}
		else if (mNum == MENU_OFFSET_AFTER_LAST_ENTRY)
		{
			break;
		}

		if (mNum < AES_NUM_KEYS)
		{
			uint8_t rec = (uint8_t)(mNum + 1);
			recLabel(rec, label, sizeof label);
			if (!recHasKey(rec))
			{
				snprintf(vb, sizeof vb, "---");
			}
			else if (kindOfSlot(rec) == KIND_BP)
			{
				snprintf(vb, sizeof vb, "%s", kindShort(KIND_BP));   // TYT BP sends no key ID
			}
			else
			{
				snprintf(vb, sizeof vb, "%s %u", kindShort(kindOfSlot(rec)), dmrAesKeyWireId(rec));
			}
			snprintf(buf, sizeof buf, "%.11s:%s", label, vb);
		}
		else
		{
			if (s_aes.txKeyId == 0)
			{
				snprintf(buf, sizeof buf, "Global TX key:%s", currentLanguage->off);
			}
			else
			{
				snprintf(buf, sizeof buf, "Global TX key:%u", s_aes.txKeyId);
			}
		}

		// Colour the value after the ':' like the other option menus.
		const char *colon = strchr(buf, ':');
		int optStart = colon ? (int)(colon - buf + 1) : 0;
		menuDisplayEntry(i, mNum, buf, optStart, THEME_ITEM_FG_MENU_ITEM, THEME_ITEM_FG_OPTIONS_VALUE, THEME_ITEM_BG);
	}

	displayRender();
}

// The global TX key steps through the records that hold a key (and 0 = off).
static void changeSetting(int idx, int dir)
{
	if (idx == AES_ITEM_GLOBAL_TX)
	{
		int v = s_aes.txKeyId;
		for (int n = 0; n <= KS_MAX_RECORDS; n++)
		{
			v += dir;
			if (v < 0)               { v = 0; break; }
			if (v > KS_MAX_RECORDS)  { v = s_aes.txKeyId; break; }
			if ((v == 0) || recHasKey((uint8_t)v)) { break; }
		}
		if ((uint8_t)v != s_aes.txKeyId)
		{
			s_aes.txKeyId = (uint8_t)v;
			s_aes.dirtyTx = true;
		}
	}
}

static void handleEvent(uiEvent_t *ev, menuStatus_t *exitCode)
{
	if ((ev->events & KEY_EVENT) == 0)
	{
		return;
	}

	if (KEYCHECK_PRESS(ev->keys, KEY_DOWN))
	{
		menuSystemMenuIncrement(&menuDataGlobal.currentItemIndex, AES_NUM_ITEMS);
		*exitCode |= MENU_STATUS_LIST_TYPE;
		updateScreen();
		return;
	}
	if (KEYCHECK_PRESS(ev->keys, KEY_UP))
	{
		menuSystemMenuDecrement(&menuDataGlobal.currentItemIndex, AES_NUM_ITEMS);
		*exitCode |= MENU_STATUS_LIST_TYPE;
		updateScreen();
		return;
	}
	if (KEYCHECK_SHORTUP(ev->keys, KEY_RED))
	{
		applyChanges();
		menuSystemPopPreviousMenu();
		return;
	}

	int idx = menuDataGlobal.currentItemIndex;

	if (idx < AES_NUM_KEYS)
	{
		int keyId = idx + 1;

		// SK2 + GREEN empties the record (deliberate combo guards against accidental wipe).
		if (KEYCHECK_SHORTUP(ev->keys, KEY_GREEN) && BUTTONCHECK_DOWN(ev, BUTTON_SK2))
		{
			dmrAesClearKey((uint8_t)keyId);
			if (s_aes.txKeyId == keyId) { s_aes.txKeyId = 0; }   // the store cleared its TX selection too
			updateScreen();
			return;
		}
		// GREEN opens the action list for this record: a kind (then the hex editor), or Key ID.
		// It starts on the kind the record already holds (AES-256 when empty).
		if (KEYCHECK_SHORTUP(ev->keys, KEY_GREEN))
		{
			s_aes.choosing  = true;
			s_aes.editKeyId = (uint8_t)keyId;
			s_aes.newKind   = recHasKey((uint8_t)keyId) ? kindOfSlot((uint8_t)keyId) : KIND_AES;
			s_aes.choice    = s_aes.newKind;
			chooserUpdateScreen();
			return;
		}
	}
	else
	{
		if (KEYCHECK_SHORTUP(ev->keys, KEY_GREEN))
		{
			applyChanges();
			menuSystemPopPreviousMenu();
			return;
		}
		if (KEYCHECK_PRESS(ev->keys, KEY_RIGHT))
		{
			changeSetting(idx, +1);
			updateScreen();
			return;
		}
		if (KEYCHECK_PRESS(ev->keys, KEY_LEFT))
		{
			changeSetting(idx, -1);
			updateScreen();
			return;
		}
	}
}

// ---- action list: record -> AES-256 / ARC4 / TYT EP / TYT BP (enter a new key) / Key ID (/ View key) -----
// The rows after the four kinds are only offered when they apply: Key ID when the record holds a key that
// goes on the air with one (not TYT BP), View key in dev builds when it holds a key.
enum { CH_AES = KIND_AES, CH_EP = KIND_EP, CH_TYT = KIND_TYT, CH_BP = KIND_BP, CH_KEYID, CH_VIEW };
#define CH_ROW_Y0   26
#define CH_ROW_H    10    // up to six rows end above the hints at y = 88

static bool slotHasKey(void)
{
	return recHasKey(s_aes.editKeyId);
}

static bool offerKeyId(void)
{
	return slotHasKey() && (kindOfSlot(s_aes.editKeyId) != KIND_BP);
}

// The rows of the action list, in order (a row's value is its CH_* code).
static int chooserRows(uint8_t rows[CH_VIEW + 1])
{
	int n = 0;
	rows[n++] = CH_AES;
	rows[n++] = CH_EP;
	rows[n++] = CH_TYT;
	rows[n++] = CH_BP;
	if (offerKeyId()) { rows[n++] = CH_KEYID; }
#if DMR_KEY_VIEW
	if (slotHasKey()) { rows[n++] = CH_VIEW; }
#endif
	return n;
}

static const char *kindName(uint8_t kind)
{
	return (kind == KIND_EP) ? "ARC4" : ((kind == KIND_TYT) ? "TYT EP" : ((kind == KIND_BP) ? "TYT BP" : "AES-256"));
}

static void openEditor(void)
{
	s_aes.choosing  = false;
	s_aes.idEditing = false;
	s_aes.editing   = true;
	s_aes.editLen   = kindNibbles(s_aes.newKind);
	s_aes.editPos   = 0;
	memset(s_aes.nib, 0, sizeof s_aes.nib);
	editorUpdateScreen();
}

static void chooserUpdateScreen(void)
{
	char title[24];
	char row[28];
	char now[28];
	uint8_t rows[CH_VIEW + 1];
	int n = chooserRows(rows);

	displayClearBuf();
	recLabel(s_aes.editKeyId, title, sizeof title);
	displayPrintCentered(2, title, FONT_SIZE_2);
	if (!slotHasKey())
	{
		snprintf(now, sizeof now, "empty: choose a kind");
	}
	else if (kindOfSlot(s_aes.editKeyId) == KIND_BP)
	{
		snprintf(now, sizeof now, "now: %s", kindName(KIND_BP));
	}
	else
	{
		snprintf(now, sizeof now, "now: %s, ID %u", kindName(kindOfSlot(s_aes.editKeyId)), dmrAesKeyWireId(s_aes.editKeyId));
	}
	displayPrintCentered(14, now, FONT_SIZE_1);

	for (int i = 0; i < n; i++)
	{
		const char *name = (rows[i] == CH_VIEW) ? "View key" : ((rows[i] == CH_KEYID) ? "Key ID" : kindName(rows[i]));
		snprintf(row, sizeof row, "%c %s %c", (s_aes.choice == rows[i]) ? '>' : ' ', name, (s_aes.choice == rows[i]) ? '<' : ' ');
		displayPrintCentered(CH_ROW_Y0 + i * CH_ROW_H, row, FONT_SIZE_1);
	}

	displayPrintCentered(88, "U/D: choose", FONT_SIZE_1);
	displayPrintCentered(100, (s_aes.choice == CH_VIEW) ? "GRN:show key" :
			((s_aes.choice == CH_KEYID) ? "GRN:change ID" : "GRN:enter new key"), FONT_SIZE_1);
	displayPrintCentered(112, "RED:back", FONT_SIZE_1);

	displayRender();
}

static void chooserHandleEvent(uiEvent_t *ev)
{
	uint8_t rows[CH_VIEW + 1];
	int n = chooserRows(rows);
	int at = 0;

	if ((ev->events & KEY_EVENT) == 0)
	{
		return;
	}
	for (int i = 0; i < n; i++) { if (rows[i] == s_aes.choice) { at = i; } }

	if (KEYCHECK_SHORTUP(ev->keys, KEY_RED))
	{
		s_aes.choosing = false;
		updateScreen();
		return;
	}
	if (KEYCHECK_PRESS(ev->keys, KEY_DOWN))
	{
		s_aes.choice = rows[(at + 1) % n];
		chooserUpdateScreen();
		return;
	}
	if (KEYCHECK_PRESS(ev->keys, KEY_UP))
	{
		s_aes.choice = rows[(at + n - 1) % n];
		chooserUpdateScreen();
		return;
	}
	if (KEYCHECK_SHORTUP(ev->keys, KEY_GREEN))
	{
#if DMR_KEY_VIEW
		if (s_aes.choice == CH_VIEW)
		{
			s_aes.choosing = false;
			s_aes.viewing  = true;
			viewUpdateScreen();
			return;
		}
#endif
		if (s_aes.choice == CH_KEYID)
		{
			s_aes.choosing  = false;
			s_aes.idEditing = true;
			s_aes.idValue   = dmrAesKeyWireId(s_aes.editKeyId);
			s_aes.idTyping  = false;
			idUpdateScreen();
			return;
		}
		s_aes.newKind = s_aes.choice;   // CH_AES / CH_EP / CH_TYT / CH_BP are the kinds
		openEditor();
		return;
	}
}

// ---- key-ID editor: the ID this record's key is known by on the air (0..255) ---------------------------
static void idUpdateScreen(void)
{
	char title[24];
	char val[20];

	displayClearBuf();
	recLabel(s_aes.editKeyId, title, sizeof title);
	displayPrintCentered(2, title, FONT_SIZE_2);
	displayPrintCentered(14, "key ID on the air", FONT_SIZE_1);
	snprintf(val, sizeof val, "%u", s_aes.idValue);
	displayPrintCentered(34, val, FONT_SIZE_3);
	snprintf(val, sizeof val, "0x%02X", s_aes.idValue);
	displayPrintCentered(60, val, FONT_SIZE_2);

	displayPrintCentered(76, "0-9 type  U/D:+-1", FONT_SIZE_1);
	displayPrintCentered(88, "L/R:+-16", FONT_SIZE_1);
	displayPrintCentered(100, "GRN:save", FONT_SIZE_1);
	displayPrintCentered(112, "RED:cancel", FONT_SIZE_1);

	displayRender();
}

static void idHandleEvent(uiEvent_t *ev)
{
	if ((ev->events & KEY_EVENT) == 0)
	{
		return;
	}

	if (KEYCHECK_SHORTUP(ev->keys, KEY_RED))
	{
		s_aes.idEditing = false;
		updateScreen();
		return;
	}
	if (KEYCHECK_SHORTUP(ev->keys, KEY_GREEN))
	{
		dmrAesSetKeyWireId(s_aes.editKeyId, (uint8_t)s_aes.idValue);
		s_aes.idEditing = false;
		updateScreen();
		return;
	}
	if (KEYCHECK_PRESS(ev->keys, KEY_UP))         { s_aes.idValue = (uint16_t)((s_aes.idValue + 1) & 0xFF); }
	else if (KEYCHECK_PRESS(ev->keys, KEY_DOWN))  { s_aes.idValue = (uint16_t)((s_aes.idValue + 255) & 0xFF); }
	else if (KEYCHECK_PRESS(ev->keys, KEY_RIGHT)) { s_aes.idValue = (uint16_t)((s_aes.idValue + 16) & 0xFF); }
	else if (KEYCHECK_PRESS(ev->keys, KEY_LEFT))  { s_aes.idValue = (uint16_t)((s_aes.idValue + 240) & 0xFF); }
	else if (KEYCHECK_SHORTUP_NUMBER(ev->keys))
	{
		// Digits type a decimal number; a digit that would pass 255 starts a new number.
		uint16_t d = (uint16_t)(ev->keys.key - '0');
		uint16_t v = s_aes.idTyping ? (uint16_t)(s_aes.idValue * 10 + d) : d;
		s_aes.idValue  = (v > 255) ? d : v;
		s_aes.idTyping = true;
		idUpdateScreen();
		return;
	}
	else
	{
		return;
	}
	s_aes.idTyping = false;
	idUpdateScreen();
}

#if DMR_KEY_VIEW
// ---- dev builds: show the stored key (DMR_KEY_VIEW in crypto/dmr_aes_hook.h; the BUILD.md documents the risk) -------------
static void viewUpdateScreen(void)
{
	uint8_t key[DMR_AES_KEY_BYTES];
	char line[GRID_COLS + 1];
	char title[24];
	int kind = dmrAesViewKey(s_aes.editKeyId, key);
	int nbytes = (kind == 2) ? DMR_EP_KEY_BYTES : ((kind == 3) ? DMR_TYT_EP_KEY_BYTES : ((kind == 4) ? TYT_BP_KEY_BYTES : DMR_AES_KEY_BYTES));

	displayClearBuf();
	snprintf(title, sizeof title, "Key %d %s", s_aes.editKeyId, (kind == 2) ? "ARC4" : ((kind == 3) ? "TYT EP" : ((kind == 4) ? "TYT BP" : "AES-256")));
	displayPrintCentered(2, (kind == 0) ? "empty" : title, FONT_SIZE_2);

	for (int r = 0; r < GRID_ROWS && (r * GRID_COLS / 2) < nbytes && kind != 0; r++)
	{
		int n = 0;
		for (int c = 0; c < GRID_COLS / 2 && (r * GRID_COLS / 2 + c) < nbytes; c++)
		{
			uint8_t b = key[r * (GRID_COLS / 2) + c];
			line[n++] = hexChar(b >> 4);
			line[n++] = hexChar(b & 0x0F);
		}
		line[n] = 0;
		displayPrintAt(GRID_X0, GRID_Y0 + r * GRID_ROWH, line, FONT_SIZE_2);
	}
	memset(key, 0, sizeof key);

	if ((kind != 0) && (kind != 4))   // TYT BP sends no key ID
	{
		char sig[24];
		snprintf(sig, sizeof sig, "key ID %u (0x%02X)", dmrAesKeyWireId(s_aes.editKeyId), dmrAesKeyWireId(s_aes.editKeyId));
		displayPrintCentered(88, sig, FONT_SIZE_1);
	}

	displayPrintCentered(112, "RED:back", FONT_SIZE_1);
	displayRender();
}

static void viewHandleEvent(uiEvent_t *ev)
{
	if ((ev->events & KEY_EVENT) == 0)
	{
		return;
	}
	if (KEYCHECK_SHORTUP(ev->keys, KEY_RED) || KEYCHECK_SHORTUP(ev->keys, KEY_GREEN))
	{
		s_aes.viewing = false;
		updateScreen();
	}
}
#endif

static void editorUpdateScreen(void)
{
	char line[GRID_COLS + 1];
	char title[20];

	displayClearBuf();
	snprintf(title, sizeof title, "Key %d %s", s_aes.editKeyId, kindName(s_aes.newKind));
	displayPrintCentered(2, title, FONT_SIZE_2);
	displayPrintCentered(14, (s_aes.newKind == KIND_EP) ? "40-bit: 10 hex" :
			((s_aes.newKind == KIND_TYT) ? "128-bit: 32 hex" :
			((s_aes.newKind == KIND_BP) ? "16-bit: 4 hex, not 0000" : "as in TYT CPS")), FONT_SIZE_1);

	for (int r = 0; r < GRID_ROWS; r++)
	{
		int n = s_aes.editLen - r * GRID_COLS;   // nibbles of this row inside the key
		if (n <= 0) { break; }
		if (n > GRID_COLS) { n = GRID_COLS; }
		for (int c = 0; c < n; c++)
		{
			line[c] = hexChar(s_aes.nib[r * GRID_COLS + c]);
		}
		line[n] = 0;
		displayPrintAt(GRID_X0, GRID_Y0 + r * GRID_ROWH, line, FONT_SIZE_2);
	}

	// Cursor box around the focused nibble.
	int cr = s_aes.editPos / GRID_COLS;
	int cc = s_aes.editPos % GRID_COLS;
	displayDrawRect(GRID_X0 + cc * GRID_CHARW - 1, GRID_Y0 + cr * GRID_ROWH - 2, GRID_CHARW + 1, FONT_SIZE_2_HEIGHT + 3, false);

	displayPrintCentered(88, "U/D:0-F  L/R:move", FONT_SIZE_1);
	displayPrintCentered(100, "0-9 type  GRN:save", FONT_SIZE_1);
	displayPrintCentered(112, "RED:cancel", FONT_SIZE_1);

	displayRender();
}

static void editorSave(void)
{
	uint8_t key[DMR_AES_KEY_BYTES];
	int nbytes = s_aes.editLen / 2;

	memset(key, 0, sizeof key);
	for (int i = 0; i < nbytes; i++)
	{
		key[i] = (uint8_t)((s_aes.nib[2 * i] << 4) | s_aes.nib[2 * i + 1]);
	}

	if (s_aes.newKind == KIND_EP)
	{
		dmrAesStoreKeyEp(s_aes.editKeyId, key);   // 5-byte RC4 key; replaces whatever the slot held
	}
	else if (s_aes.newKind == KIND_TYT)
	{
		dmrAesStoreKeyTytEp(s_aes.editKeyId, key);   // 16-byte TYT EP key; computes its mask
	}
	else if (s_aes.newKind == KIND_BP)
	{
		dmrAesStoreKeyBp(s_aes.editKeyId, key);      // 2-byte TYT BP key (high byte first, as typed)
	}
	else
	{
		dmrAesStoreKey(s_aes.editKeyId, key);     // also reloads the key store -> immediate effect, no reboot
	}

	memset(key, 0, sizeof key);
	memset(s_aes.nib, 0, sizeof s_aes.nib);

	s_aes.editing = false;
	updateScreen();
}

static void editorHandleEvent(uiEvent_t *ev)
{
	if ((ev->events & KEY_EVENT) == 0)
	{
		return;
	}

	if (KEYCHECK_SHORTUP(ev->keys, KEY_RED))
	{
		memset(s_aes.nib, 0, sizeof s_aes.nib);
		s_aes.editing = false;
		updateScreen();
		return;
	}
	if (KEYCHECK_SHORTUP(ev->keys, KEY_GREEN))
	{
		editorSave();
		return;
	}
	if (KEYCHECK_PRESS(ev->keys, KEY_LEFT))
	{
		if (s_aes.editPos > 0) { s_aes.editPos--; }
		editorUpdateScreen();
		return;
	}
	if (KEYCHECK_PRESS(ev->keys, KEY_RIGHT))
	{
		if (s_aes.editPos < (int16_t)s_aes.editLen - 1) { s_aes.editPos++; }
		editorUpdateScreen();
		return;
	}
	if (KEYCHECK_PRESS(ev->keys, KEY_UP))
	{
		s_aes.nib[s_aes.editPos] = (uint8_t)((s_aes.nib[s_aes.editPos] + 1) & 0x0F);
		editorUpdateScreen();
		return;
	}
	if (KEYCHECK_PRESS(ev->keys, KEY_DOWN))
	{
		s_aes.nib[s_aes.editPos] = (uint8_t)((s_aes.nib[s_aes.editPos] + 15) & 0x0F);
		editorUpdateScreen();
		return;
	}
	if (KEYCHECK_SHORTUP_NUMBER(ev->keys))
	{
		s_aes.nib[s_aes.editPos] = (uint8_t)(ev->keys.key - '0');
		if (s_aes.editPos < (int16_t)s_aes.editLen - 1) { s_aes.editPos++; }
		editorUpdateScreen();
		return;
	}
}

