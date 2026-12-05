/*
 * menuAESKeys.c — on-radio management of the DMRA AES-256 key store.
 *
 * Lets the user enter/replace/clear the AES key slots and pick the global TX key,
 * all without a PC. (Per-channel privacy is set in the Channel Details menu.)
 * A slot holds an AES-256 key (64 hex digits), a Motorola Enhanced Privacy (RC4) key (40 bits,
 * 10 hex digits) or a TYT Basic Privacy key (16 bits, 4 hex digits). Flow: pick a slot, GREEN,
 * choose AES-256, EP or TYT BP, GREEN, type the key.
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
#include "crypto/tyt_bp.h"
#include <string.h>


// Key-slot chooser rows (and the key kinds the editor enters).
enum { CH_AES = 0, CH_EP, CH_BP, CH_STYLE, CH_VIEW };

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
	bool     choosing;    // algorithm chooser active (shown after GREEN on a slot)
	bool     viewing;     // DEV: key viewer active (DMR_KEY_VIEW builds only)
	uint8_t  choice;      // chooser row: CH_AES, CH_EP, CH_BP, CH_STYLE, CH_VIEW (only when the slot holds a key)
	uint8_t  style;       // wire key-ID style being set for the slot (DMR_KEYID_STYLE_*)
	bool     editing;     // hex editor active
	uint8_t  editKind;    // kind being entered: CH_AES (64 nibbles), CH_EP (10) or CH_BP (4)
	uint8_t  editLen;     // nibbles in the editor: 64 (AES), 10 (EP) or 4 (TYT BP)
	uint8_t  editKeyId;   // key id being edited (1..15)
	int16_t  editPos;     // cursor nibble 0..63
	uint8_t  nib[64];     // editor nibble buffer (cleared after save/cancel)
} s_aes DMR_AES_CCM;
// NB: persistent menu state lives in CCM (above) to spare main SRAM, and the per-tick
// exit code is a LOCAL threaded through handleEvent, not a static. (The AMBE codec does
// not hardcode its buffer addresses, see codec.h; main-RAM .bss may move.)

static void updateScreen(void);
static void handleEvent(uiEvent_t *ev, menuStatus_t *exitCode);
static void editorUpdateScreen(void);
static void editorHandleEvent(uiEvent_t *ev);
static void chooserUpdateScreen(void);
static void chooserHandleEvent(uiEvent_t *ev);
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
		s_aes.viewing  = false;
		s_aes.choice   = 0;
		s_aes.style    = DMR_KEYID_STYLE_AUTO;
		s_aes.editing  = false;
		s_aes.editKind = CH_AES;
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
				uint8_t alg = dmr_aes_slot_alg((uint8_t)keyId);
				value = (alg == DMR_EP_ALG_ID) ? "EP" : ((alg == DMR_TYT_BP_ALG_ID) ? "BP" : "set");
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
		// GREEN opens the algorithm chooser for this slot (AES-256 / EP / TYT BP), then the hex editor.
		// The chooser starts on the kind the slot already holds (AES-256 when empty).
		if (KEYCHECK_SHORTUP(ev->keys, KEY_GREEN))
		{
			uint8_t alg = ((s_aes.keyMask & (1u << keyId)) != 0) ? dmr_aes_slot_alg((uint8_t)keyId) : 0;
			s_aes.choosing  = true;
			s_aes.editKeyId = (uint8_t)keyId;
			s_aes.choice    = (alg == DMR_EP_ALG_ID) ? CH_EP : ((alg == DMR_TYT_BP_ALG_ID) ? CH_BP : CH_AES);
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

// ---- chooser: slot -> AES-256 / EP / TYT BP / ID style (/ View key, dev builds) -> hex editor -------

static bool slotHasKey(void)
{
	return (s_aes.keyMask & (1u << s_aes.editKeyId)) != 0;
}

static int chooserCount(void)
{
#if DMR_KEY_VIEW
	if (slotHasKey()) { return CH_VIEW + 1; }   // slot holds a key: offer "View key"
#endif
	return CH_STYLE + 1;
}

static const char *styleName(uint8_t style)
{
	return (style == DMR_KEYID_STYLE_PLAIN) ? "Plain" : ((style == DMR_KEYID_STYLE_TYT) ? "0xF_" : "Auto");
}

// Cycle the key-ID style. An occupied slot is saved at once; an empty one is saved with its key.
static void chooserCycleStyle(int dir)
{
	s_aes.style = (uint8_t)((s_aes.style + 3 + dir) % 3);
	if (slotHasKey())
	{
		dmrAesSetKeyStyle(s_aes.editKeyId, s_aes.style);
	}
}

static void chooserUpdateScreen(void)
{
	char title[20];
	char row[24];
	uint8_t cur = slotHasKey() ? dmr_aes_slot_alg(s_aes.editKeyId) : 0;

	displayClearBuf();
	snprintf(title, sizeof title, "Key %d", s_aes.editKeyId);
	displayPrintCentered(2, title, FONT_SIZE_2);
	displayPrintCentered(14, (cur == 0) ? "slot is empty" : ((cur == DMR_EP_ALG_ID) ? "now: EP key" : ((cur == DMR_TYT_BP_ALG_ID) ? "now: TYT BP key" : "now: AES-256 key")), FONT_SIZE_1);

	for (int i = 0; i < chooserCount(); i++)
	{
		char name[16];
		if (i == CH_AES)        { snprintf(name, sizeof name, "AES-256"); }
		else if (i == CH_EP)    { snprintf(name, sizeof name, "EP (RC4)"); }
		else if (i == CH_BP)    { snprintf(name, sizeof name, "TYT BP"); }
		else if (i == CH_STYLE) { snprintf(name, sizeof name, "ID:%s", styleName(s_aes.style)); }
		else                    { snprintf(name, sizeof name, "View key"); }
		snprintf(row, sizeof row, "%c %s %c", (s_aes.choice == i) ? '>' : ' ', name, (s_aes.choice == i) ? '<' : ' ');
		displayPrintCentered(26 + i * 12, row, FONT_SIZE_2);   // 5 rows (with View key) end at y=82, above the hints
	}

	const char *hint = (s_aes.choice == CH_STYLE) ? "L/R:ID style" : ((s_aes.choice == CH_VIEW) ? "GRN:show key" : "GRN:enter key");
	displayPrintCentered(88, "U/D: choose", FONT_SIZE_1);
	displayPrintCentered(100, hint, FONT_SIZE_1);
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
	if (s_aes.choice == CH_STYLE)
	{
		if (KEYCHECK_PRESS(ev->keys, KEY_RIGHT) || KEYCHECK_SHORTUP(ev->keys, KEY_GREEN))
		{
			chooserCycleStyle(+1);
			chooserUpdateScreen();
		}
		else if (KEYCHECK_PRESS(ev->keys, KEY_LEFT))
		{
			chooserCycleStyle(-1);
			chooserUpdateScreen();
		}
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
		s_aes.editKind = s_aes.choice;
		s_aes.choosing = false;
		s_aes.editing  = true;
		s_aes.editLen  = (s_aes.editKind == CH_EP) ? (2 * DMR_EP_KEY_BYTES) :
		                 ((s_aes.editKind == CH_BP) ? (2 * TYT_BP_KEY_BYTES) : (2 * DMR_AES_KEY_BYTES));
		s_aes.editPos  = 0;
		memset(s_aes.nib, 0, sizeof s_aes.nib);
		editorUpdateScreen();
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
	int nbytes = (kind == 2) ? DMR_EP_KEY_BYTES : ((kind == 3) ? TYT_BP_KEY_BYTES : DMR_AES_KEY_BYTES);

	displayClearBuf();
	snprintf(title, sizeof title, "Key %d %s", s_aes.editKeyId, (kind == 2) ? "EP" : ((kind == 3) ? "TYT BP" : "AES-256"));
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

	if ((kind != 0) && (kind != 3))   // TYT BP sends no key ID
	{
		// How this key's ID goes out on the air when TX'ing with it: the style, and the byte it produces.
		uint8_t alg  = (kind == 2) ? DMR_EP_ALG_ID : DMR_ALG_AES256;
		uint8_t sty  = dmrAesKeyStyle(s_aes.editKeyId);
		char sig[24];
		snprintf(sig, sizeof sig, "TX ID:%s 0x%02X", styleName(sty), dmr_wire_key_id(alg, s_aes.editKeyId, sty));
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
	snprintf(title, sizeof title, (s_aes.editKind == CH_EP) ? "Enter EP Key %d" : ((s_aes.editKind == CH_BP) ? "Enter BP Key %d" : "Enter Key %d"), s_aes.editKeyId);
	displayPrintCentered(2, title, FONT_SIZE_2);
	displayPrintCentered(14, (s_aes.editKind == CH_EP) ? "40-bit: 10 hex" : ((s_aes.editKind == CH_BP) ? "16-bit: 4 hex, not 0000" : "as in TYT CPS"), FONT_SIZE_1);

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
	if (s_aes.editKind == CH_EP)
	{
		dmrAesStoreKeyEp(s_aes.editKeyId, key);   // 5-byte RC4 key; replaces whatever the slot held
	}
	else if (s_aes.editKind == CH_BP)
	{
		dmrAesStoreKeyBp(s_aes.editKeyId, key);   // 2-byte TYT BP key (high byte first, as typed)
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

