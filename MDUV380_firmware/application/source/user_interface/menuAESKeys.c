/*
 * menuAESKeys.c — on-radio management of the DMRA AES-256 key store.
 *
 * Lets the user enter/replace/clear the AES key slots and pick the global TX key,
 * all without a PC. (Per-channel privacy is set in the Channel Details menu.)
 * A slot holds an AES-256 key (64 hex digits), a Motorola Enhanced Privacy (RC4) key (40 bits, 10 hex
 * digits) or a TYT EP key (the stock TYT "Enhanced" mode, 128 bits, 32 hex digits; scrambling, not
 * encryption: see crypto/dmr_tyt_ep.h) or a TYT Basic Privacy key (16 bits, 4 hex digits; see crypto/tyt_bp.h).
 * Flow: pick a slot, GREEN, choose the algorithm, GREEN, type the key.
 * Keys are stored in the same OpenGD77 custom-data "AESK" block
 * (SPI-flash 0x20000) the host aes_key_store.py / the CHIRP module use, so the
 * format is shared (see crypto/dmr_aes_hook.c). Key material is never displayed.
 *
 * Persistent menu state lives in CCM (.aes_ccmram) — not
 * required (the AMBE codec addresses its buffers via the pointer passed in r1, so
 * its RAM placement floats freely), just tidy: it keeps this state alongside the
 * other AES state and out of scarce main RAM. CCM is not zeroed at boot, so all of
 * it is initialised on isFirstRun before use.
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


// List layout: 15 key-slot rows (keyId 1..15) then the global TX-key row.
#define AES_NUM_KEYS        15
enum
{
	AES_ITEM_GLOBAL_TX = AES_NUM_KEYS, // 15
	AES_NUM_ITEMS                      // 16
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
	uint16_t keyMask;     // bit k set => keyId k (1..15) has a stored key
	uint8_t  txKeyId;     // working copy of the global TX selector (0 = off)
	bool     dirtyTx;     // global TX selector changed (persist on exit)
	bool     choosing;    // algorithm list active (shown after GREEN on a slot)
	bool     styling;     // key-ID list active (after GREEN on AES-256 or ARC4)
	bool     viewing;     // DEV: key viewer active (DMR_KEY_VIEW builds only)
	uint8_t  choice;      // algorithm row: 0 = AES-256, 1 = ARC4, 2 = TYT EP, 3 = View key (only when the slot holds a key)
	uint8_t  styleChoice; // key-ID row: 0 = Plain, 1 = TYT (0xF_)
	uint8_t  style;       // wire key-ID style being set for the slot (DMR_KEYID_STYLE_*)
	bool     editing;     // hex editor active
	uint8_t  newKind;     // kind being entered: KIND_AES (64 nibbles), KIND_EP (10), KIND_TYT (32), KIND_BP (4)
	uint8_t  editLen;     // nibbles in the editor: 64, 10, 32 or 4
	uint8_t  editKeyId;   // key id being edited (1..15)
	int16_t  editPos;     // cursor nibble 0..63
	uint8_t  nib[64];     // editor nibble buffer (cleared after save/cancel)
} s_aes DMR_AES_CCM;
// The kinds a slot can hold, in chooser order (the chooser rows CH_AES/CH_EP/CH_TYT/CH_BP below match them).
enum { KIND_AES = 0, KIND_EP = 1, KIND_TYT = 2, KIND_BP = 3 };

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

// NB: persistent menu state lives in CCM (above) to spare main SRAM, and the per-tick
// exit code is a LOCAL threaded through handleEvent, not a static. (The AMBE codec does
// not hardcode its buffer addresses, see codec.h; main-RAM .bss may move.)

static void updateScreen(void);
static void handleEvent(uiEvent_t *ev, menuStatus_t *exitCode);
static void editorUpdateScreen(void);
static void editorHandleEvent(uiEvent_t *ev);
static void chooserUpdateScreen(void);
static void chooserHandleEvent(uiEvent_t *ev);
static void styleUpdateScreen(void);
static void styleHandleEvent(uiEvent_t *ev);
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
		dmrAesEnsureCustomDataRegion();
		dmrAesSetTxKeyId(s_aes.txKeyId);
		s_aes.dirtyTx = false;
	}
}

menuStatus_t menuAESKeys(uiEvent_t *ev, bool isFirstRun)
{
	if (isFirstRun)
	{
		s_aes.choosing = false;
		s_aes.styling  = false;
		s_aes.viewing  = false;
		s_aes.choice   = 0;
		s_aes.styleChoice = 0;
		s_aes.style    = DMR_KEYID_STYLE_AUTO;
		s_aes.editing  = false;
		s_aes.newKind  = KIND_AES;
		s_aes.editLen  = 64;
		s_aes.dirtyTx  = false;
		s_aes.editPos  = 0;
		s_aes.editKeyId = 0;
		memset(s_aes.nib, 0, sizeof s_aes.nib);

		s_aes.keyMask  = dmrAesGetKeyMask();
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
		else if (s_aes.styling)
		{
			styleHandleEvent(ev);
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

static void updateScreen(void)
{
	char buf[16 + LANGUAGE_TEXTS_LENGTH];  // "Global TX key:" prefix + max language value (off); avoids -Wformat-truncation
	char vb[12];

	displayClearBuf();
	menuDisplayTitle("Crypto Keys");

	for (int i = MENU_START_ITERATION_VALUE; i <= MENU_END_ITERATION_VALUE; i++)
	{
		int mNum = menuGetMenuOffset(AES_NUM_ITEMS, i);
		const char *value;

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
			int keyId = mNum + 1;
			if (s_aes.keyMask & (1u << keyId))
			{
				uint8_t kind = kindOfSlot((uint8_t)keyId);
				value = kindName(kind);
			}
			else
			{
				value = "---";
			}
			snprintf(buf, sizeof buf, "Key %d:%s", keyId, value);
		}
		else if (mNum == AES_ITEM_GLOBAL_TX)
		{
			if (s_aes.txKeyId == 0)
			{
				value = currentLanguage->off;
			}
			else
			{
				snprintf(vb, sizeof vb, "%d", s_aes.txKeyId);
				value = vb;
			}
			snprintf(buf, sizeof buf, "Global TX key:%s", value);
		}

		// Colour the value after the ':' like the other option menus.
		const char *colon = strchr(buf, ':');
		int optStart = colon ? (int)(colon - buf + 1) : 0;
		menuDisplayEntry(i, mNum, buf, optStart, THEME_ITEM_FG_MENU_ITEM, THEME_ITEM_FG_OPTIONS_VALUE, THEME_ITEM_BG);
	}

	displayRender();
}

static void changeSetting(int idx, int dir)
{
	if (idx == AES_ITEM_GLOBAL_TX)
	{
		int v = (int)s_aes.txKeyId + dir;
		if (v < 0)  { v = 0; }
		if (v > 15) { v = 15; }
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

		// SK2 + GREEN clears the slot (deliberate combo guards against accidental wipe).
		if (KEYCHECK_SHORTUP(ev->keys, KEY_GREEN) && BUTTONCHECK_DOWN(ev, BUTTON_SK2))
		{
			dmrAesEnsureCustomDataRegion();
			dmrAesClearKey((uint8_t)keyId);
			s_aes.keyMask = dmrAesGetKeyMask();
			updateScreen();
			return;
		}
		// GREEN opens the algorithm list for this slot (AES-256 / ARC4 / TYT EP), then the key-ID list
		// (AES-256 and ARC4 only), then the hex editor.
		// The chooser starts on the kind the slot already holds (AES-256 when empty).
		if (KEYCHECK_SHORTUP(ev->keys, KEY_GREEN))
		{
			s_aes.choosing  = true;
			s_aes.editKeyId = (uint8_t)keyId;
			s_aes.newKind   = ((s_aes.keyMask & (1u << keyId)) != 0) ? kindOfSlot((uint8_t)keyId) : KIND_AES;
			s_aes.choice    = s_aes.newKind;
			s_aes.style     = dmrAesKeyStyle((uint8_t)keyId);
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

// ---- algorithm list: slot -> AES-256 / ARC4 / TYT EP / TYT BP (/ View key, dev builds) -------------------
// ---- then, for AES-256 and ARC4, the key-ID list: Plain / TYT (0xF_) -> hex editor ---------------------------
enum { CH_AES = KIND_AES, CH_EP = KIND_EP, CH_TYT = KIND_TYT, CH_BP = KIND_BP, CH_VIEW };
enum { ST_PLAIN = 0, ST_TYT = 1, ST_COUNT };
#define CH_ROW_Y0   30
#define CH_ROW_H    11    // five rows (with View key) end above the hints at y = 88

static bool slotHasKey(void)
{
	return (s_aes.keyMask & (1u << s_aes.editKeyId)) != 0;
}

static int chooserCount(void)
{
#if DMR_KEY_VIEW
	if (slotHasKey()) { return CH_VIEW + 1; }   // slot holds a key: offer "View key"
#endif
	return CH_BP + 1;
}

static const char *kindName(uint8_t kind)
{
	return (kind == KIND_EP) ? "ARC4" : ((kind == KIND_TYT) ? "TYT EP" : ((kind == KIND_BP) ? "TYT BP" : "AES-256"));
}

static const char *styleName(uint8_t style)
{
	return (style == DMR_KEYID_STYLE_PLAIN) ? "Plain" : ((style == DMR_KEYID_STYLE_TYT) ? "TYT (0xF_)" : "Auto");
}

// The key-ID row to start on: the slot's stored style, with Auto shown as what it sends for this algorithm
// (dmr_wire_key_id: 0xF0|id for AES-256, the plain id for ARC4).
static uint8_t styleRowFor(uint8_t style, uint8_t kind)
{
	if (style == DMR_KEYID_STYLE_PLAIN) { return ST_PLAIN; }
	if (style == DMR_KEYID_STYLE_TYT)   { return ST_TYT; }
	return (kind == KIND_EP) ? ST_PLAIN : ST_TYT;
}

static void openEditor(void)
{
	s_aes.choosing = false;
	s_aes.styling  = false;
	s_aes.editing  = true;
	s_aes.editLen  = kindNibbles(s_aes.newKind);
	s_aes.editPos  = 0;
	memset(s_aes.nib, 0, sizeof s_aes.nib);
	editorUpdateScreen();
}

static void chooserUpdateScreen(void)
{
	char title[20];
	char row[24];
	char now[24];

	displayClearBuf();
	snprintf(title, sizeof title, "Key %d", s_aes.editKeyId);
	displayPrintCentered(2, title, FONT_SIZE_2);
	if (slotHasKey())
	{
		snprintf(now, sizeof now, "now: %s key", kindName(kindOfSlot(s_aes.editKeyId)));
	}
	else
	{
		snprintf(now, sizeof now, "slot is empty");
	}
	displayPrintCentered(14, now, FONT_SIZE_1);

	for (int i = 0; i < chooserCount(); i++)
	{
		const char *name = (i == CH_VIEW) ? "View key" : kindName((uint8_t)i);
		snprintf(row, sizeof row, "%c %s %c", (s_aes.choice == i) ? '>' : ' ', name, (s_aes.choice == i) ? '<' : ' ');
		displayPrintCentered(CH_ROW_Y0 + i * CH_ROW_H, row, FONT_SIZE_2);
	}

	displayPrintCentered(88, "U/D: choose", FONT_SIZE_1);
	displayPrintCentered(100, (s_aes.choice == CH_VIEW) ? "GRN:show key" : "GRN:next", FONT_SIZE_1);
	displayPrintCentered(112, "RED:back", FONT_SIZE_1);

	displayRender();
}

static void chooserHandleEvent(uiEvent_t *ev)
{
	int n = chooserCount();

	if ((ev->events & KEY_EVENT) == 0)
	{
		return;
	}

	if (KEYCHECK_SHORTUP(ev->keys, KEY_RED))
	{
		s_aes.choosing = false;
		updateScreen();
		return;
	}
	if (KEYCHECK_PRESS(ev->keys, KEY_DOWN))
	{
		s_aes.choice = (uint8_t)((s_aes.choice + 1) % n);
		chooserUpdateScreen();
		return;
	}
	if (KEYCHECK_PRESS(ev->keys, KEY_UP))
	{
		s_aes.choice = (uint8_t)((s_aes.choice + n - 1) % n);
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
		s_aes.newKind = s_aes.choice;   // CH_AES / CH_EP / CH_TYT / CH_BP are the kinds
		if ((s_aes.newKind == KIND_TYT) || (s_aes.newKind == KIND_BP))
		{
			openEditor();               // TYT EP and TYT BP send no key ID: nothing to choose
			return;
		}
		s_aes.styleChoice = styleRowFor(s_aes.style, s_aes.newKind);
		s_aes.choosing = false;
		s_aes.styling  = true;
		styleUpdateScreen();
		return;
	}
}

// Keeping the stored key is offered when the slot already holds a key of the algorithm just chosen.
static bool styleCanKeepKey(void)
{
	return slotHasKey() && (kindOfSlot(s_aes.editKeyId) == s_aes.newKind);
}

static void styleUpdateScreen(void)
{
	char title[20];
	char row[24];

	displayClearBuf();
	snprintf(title, sizeof title, "Key %d %s", s_aes.editKeyId, kindName(s_aes.newKind));
	displayPrintCentered(2, title, FONT_SIZE_2);
	displayPrintCentered(14, "key ID on the air", FONT_SIZE_1);

	for (int i = 0; i < ST_COUNT; i++)
	{
		const char *name = (i == ST_PLAIN) ? "Plain" : "TYT (0xF_)";
		snprintf(row, sizeof row, "%c %s %c", (s_aes.styleChoice == i) ? '>' : ' ', name, (s_aes.styleChoice == i) ? '<' : ' ');
		displayPrintCentered(CH_ROW_Y0 + i * CH_ROW_H, row, FONT_SIZE_2);
	}

	displayPrintCentered(76, "GRN:enter key", FONT_SIZE_1);
	displayPrintCentered(88, styleCanKeepKey() ? "SK2+GRN:keep key" : "U/D: choose", FONT_SIZE_1);
	displayPrintCentered(100, styleCanKeepKey() ? "U/D: choose" : "", FONT_SIZE_1);
	displayPrintCentered(112, "RED:back", FONT_SIZE_1);

	displayRender();
}

static void styleHandleEvent(uiEvent_t *ev)
{
	if ((ev->events & KEY_EVENT) == 0)
	{
		return;
	}

	if (KEYCHECK_SHORTUP(ev->keys, KEY_RED))
	{
		s_aes.styling  = false;
		s_aes.choosing = true;
		chooserUpdateScreen();
		return;
	}
	if (KEYCHECK_PRESS(ev->keys, KEY_DOWN) || KEYCHECK_PRESS(ev->keys, KEY_UP))
	{
		s_aes.styleChoice = (uint8_t)((s_aes.styleChoice + 1) % ST_COUNT);
		styleUpdateScreen();
		return;
	}
	if (KEYCHECK_SHORTUP(ev->keys, KEY_GREEN))
	{
		s_aes.style = (s_aes.styleChoice == ST_PLAIN) ? DMR_KEYID_STYLE_PLAIN : DMR_KEYID_STYLE_TYT;
		if (BUTTONCHECK_DOWN(ev, BUTTON_SK2) && styleCanKeepKey())
		{
			dmrAesSetKeyStyle(s_aes.editKeyId, s_aes.style);   // the key stays; only its ID style changes
			s_aes.styling = false;
			updateScreen();
			return;
		}
		openEditor();                    // the style is saved with the key
		return;
	}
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
	displayPrintCentered(2, (kind == 0) ? "slot empty" : title, FONT_SIZE_2);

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

	if (kind == 3)
	{
		// TYT EP announces 0xF0|slot in its burst-F single block, whatever the ID style.
		char sig[24];
		snprintf(sig, sizeof sig, "TX ID: 0x%02X", dmr_tyt_ep_wire_key_id(s_aes.editKeyId));
		displayPrintCentered(88, sig, FONT_SIZE_1);
	}
	else if ((kind != 0) && (kind != 4))   // TYT BP sends no key ID
	{
		// How this key's ID goes out on the air when TX'ing with it: the style, and the byte it produces.
		uint8_t alg  = (kind == 2) ? DMR_EP_ALG_ID : DMR_ALG_AES256;
		uint8_t sty  = dmrAesKeyStyle(s_aes.editKeyId);
		char sig[24];
		snprintf(sig, sizeof sig, "ID %s: 0x%02X", styleName(sty), dmr_wire_key_id(alg, s_aes.editKeyId, sty));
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

	dmrAesEnsureCustomDataRegion();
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

	dmrAesSetKeyStyle(s_aes.editKeyId, s_aes.style);   // no flash write when it is already what is stored
	s_aes.keyMask = dmrAesGetKeyMask();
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

