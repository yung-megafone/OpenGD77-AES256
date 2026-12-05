/* DEV: the injected-key queue of ENABLE_KEY_INJECTION builds, moved here from usb_com.c so
 * the display emulator (tools/emu) can use it without the USB stack. Fed by CPS command 0x96
 * and 0xA7 in usb_com.c, read by the main loop (applicationMain.c) and keyboard.c. */
#include "functions/ticks.h"
#include "usb/usb_com.h"

#if defined(ENABLE_KEY_INJECTION)
/* ---- DEV: USB remote keypad --------------------------------------------------
 * A small ring of keys pushed by CPS command 0x96 and replayed into the NORMAL UI
 * by usbKeyInjectTick() (called from the main loop). Each key is delivered as a
 * two-phase tap -- DOWN on one iteration, then UP (SHORTUP) on the next -- which is
 * what the menu handlers expect from a real key press. Push and pop both run on the
 * main task, so no locking is needed. Event bits mirror keyboard.h (kept as literals
 * so this stays include-independent): DOWN=0x01, UP=0x02, LONG=0x04. */
#define INJ_MOD_DOWN  0x01
#define INJ_MOD_UP    0x02
#define INJ_MOD_LONG  0x04
#define INJ_MOD_PRESS 0x08
#define INJ_RING     16
static volatile uint8_t s_injKey[INJ_RING];
static volatile uint8_t s_injFlags[INJ_RING];   /* bit0 = long press */
static volatile uint8_t s_injHead = 0, s_injTail = 0;   /* head = write, tail = read */
static volatile uint8_t s_injPhase = 0;         /* 0 = emit DOWN next, 1 = emit UP next */
static volatile uint32_t s_injPhaseTime = 0;    /* when the current phase was emitted */

/* How long to "hold" an injected long press between the DOWN and the LONG event.
 *
 * The event SEQUENCE alone is not enough -- the timing is load-bearing. A UI handler can
 * sit behind state that only clears while the key is held: uiVFOMode's sweep hotkey
 * (long-press #) is gated on FreqEnter.index == 0, and the DOWN|PRESS that starts every
 * press is also what menuGetKeypadKeyValue() turns into the first digit of a frequency
 * entry. On real hardware the ~300 ms pending-entry timeout fires during the hold and
 * clears it, so the LONG event lands with the gate open. Emitting DOWN and LONG on
 * consecutive main-loop iterations (microseconds apart) never let that timeout run, so
 * those handlers were unreachable from USB while apparently-identical ones worked.
 *
 * 600 ms comfortably exceeds that 300 ms timeout and is a realistic hold. */
#define INJ_LONG_HOLD_MS  600U

/* Pending injected FUNCTION event (see usb_com.h). 0 = none, which is safe because every
 * FUNC_* code is non-zero. 16 bits, not 8: the codes are QUICKKEY_MENUVALUE() encodings
 * that set bit 15 (e.g. FUNC_START_SCANNING = (QUICKKEY_MENU << 15) | 1). */
static volatile uint16_t s_injFunction = 0;

void usbKeyInjectPush(uint8_t key, uint8_t flags)
{
	uint8_t next = (uint8_t)((s_injHead + 1) % INJ_RING);
	if (next == s_injTail) { return; }          /* ring full -> drop */
	s_injKey[s_injHead] = key;
	s_injFlags[s_injHead] = flags;
	s_injHead = next;
}

bool usbKeyInjectTick(uint8_t *outEvent, char *outKey, uint32_t *outButtons)
{
	if (s_injTail == s_injHead) { return false; }   /* nothing queued */
	uint8_t key = s_injKey[s_injTail];
	bool isLong = ((s_injFlags[s_injTail] & 0x01) != 0);
	bool isHold = ((s_injFlags[s_injTail] & 0x02) != 0);
	*outKey = (char)key;
	/* flags bit2 = SK2 held while this key is pressed and released (BUTTON_SK2 = 0x20 in
	 * io/buttons.h). The UI reads modifier buttons straight from ev->buttons with
	 * BUTTONCHECK_DOWN(), never from a button event, so reporting the bit on the iterations
	 * that carry this key's events is all a handler sees of a real held SK2. Reaches the
	 * SK2+GREEN delete in the Messages menu and SK2+UP (wide span) in the sweep, neither of
	 * which a key alone can. */
	*outButtons = ((s_injFlags[s_injTail] & 0x04) != 0) ? 0x20u : 0u;

	/* Replay the SAME event sequence the real keypad driver produces (the state machine
	 * in keyboard.c), because the UI is written against it:
	 *
	 *   short press : DOWN|PRESS                  then UP
	 *   long press  : DOWN|PRESS  ->  LONG|DOWN   then LONG|UP
	 *
	 * The middle event is the one that matters and the one this used to get wrong. A
	 * long press is a SEQUENCE spread over time, not one richer event: the driver emits
	 * DOWN|PRESS as the key goes down (KEY_PRESS), and only later, when the long-press
	 * timer expires (KEY_WAITLONG -> KEY_REPEAT), emits LONG|DOWN -- which carries NO
	 * PRESS bit. Emitting DOWN|PRESS|LONG as a single event, as this did before, is a
	 * combination the hardware never generates: KEYCHECK_PRESS matched it first and
	 * consumed it, so KEYCHECK_LONGDOWN handlers were unreachable from USB on any key
	 * with more than one action (FRONT UP is next-channel AND start-scanning).
	 *
	 * Emitting the honest sequence makes both styles work with no special flags, and a
	 * long press correctly does NOT also fire the key's short-press action -- exactly as
	 * on the real keypad, where the release after a long press reports LONG|UP and so
	 * never satisfies KEYCHECK_SHORTUP. */
	switch (s_injPhase)
	{
		case 0:
			*outEvent = (uint8_t)(INJ_MOD_DOWN | INJ_MOD_PRESS);
			s_injPhase = (uint8_t)(isLong ? 1 : 2);
			s_injPhaseTime = ticksGetMillis();
			break;

		case 1:   /* long presses only: hold before the LONG event -- see INJ_LONG_HOLD_MS */
			if ((ticksGetMillis() - s_injPhaseTime) < INJ_LONG_HOLD_MS)
			{
				return false;   /* still "holding"; nothing to deliver this iteration */
			}
			*outEvent = (uint8_t)(INJ_MOD_LONG | INJ_MOD_DOWN);
			s_injPhase = 2;
			break;

		default:  /* release */
			s_injPhase = 0;
			s_injTail = (uint8_t)((s_injTail + 1) % INJ_RING);   /* key consumed */

			/* flags bit1 = HOLD: deliver the long press with no release event.
			 *
			 * Needed for "press and hold to enter a mode" handlers. uiVFOMode's sweep is
			 * the example: sweepScanInit() sets Scan.active, and handleEvent() then stops
			 * scanning on ANY key event whose key is not in a small exempt list -- which
			 * does not include the very key used to enter it. So the release tears the
			 * mode straight back down, one iteration after entering it. Holding leaves
			 * the mode up; the caller sends a separate key later to leave it. */
			if (isLong && isHold)
			{
				return false;
			}
			*outEvent = (uint8_t)(isLong ? (INJ_MOD_LONG | INJ_MOD_UP) : INJ_MOD_UP);
			break;
	}
	return true;
}

/* keyboardReset() for the injected key: a handler that resets the keyboard after a key's
 * DOWN expects to hear nothing more of that key -- the real driver goes to
 * KEY_WAIT_RELEASED and the physical release produces no event. The injector used to go
 * on and emit the release anyway, so a key that stopped the sweep (the "any key stops the
 * scan" barrier resets the keyboard and returns on the DOWN) then delivered a SHORTUP to
 * the normal screen: RED out of the sweep landed in Channel mode on the bench, twice.
 * Drop the key whose DOWN has been delivered; keys still queued have not been pressed. */
void usbKeyInjectReset(void)
{
	if ((s_injTail != s_injHead) && (s_injPhase != 0))
	{
		s_injPhase = 0;
		s_injTail = (uint8_t)((s_injTail + 1) % INJ_RING);
	}
}

void usbFuncInjectPush(uint16_t function)
{
	s_injFunction = function;
}

bool usbFuncInjectTick(uint16_t *outFunction)
{
	if (s_injFunction == 0)
	{
		return false;
	}
	*outFunction = s_injFunction;
	s_injFunction = 0;
	return true;
}
#endif
