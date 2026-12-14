export const OTP_LENGTH = 6;
export const EMPTY_OTP_SLOTS = ['', '', '', '', '', ''];

/**
 * Pure state transition for a single OTP slot change event.
 *
 * Supports:
 * - Clearing a slot (`rawVal === ''`) without shifting sibling slots.
 * - Typing a single digit into an empty slot (stays at `index`, never jumps left).
 * - Replacing a digit in an already-filled slot even when `maxLength` is omitted
 *   so caret-before/caret-after typing (`'39'` or `'93'` when slot held `'3'`)
 *   replaces ONLY `index` rather than truncating or overwriting `index + 1`.
 * - Multi-digit autofill (iOS SMS/TOTP `one-time-code`, password managers)
 *   entering 2-6 digits into a single box: spreads digits rightward from `index`.
 */
export function applyOtpInput(slots, index, rawVal) {
  const safeSlots = Array.from({ length: OTP_LENGTH }, (_, i) => String(slots?.[i] || '').slice(-1));
  const cleaned = String(rawVal || '').replace(/\D/g, '');
  const prevDigit = safeSlots[index] || '';

  if (cleaned.length === 0) {
    safeSlots[index] = '';
    return { slots: safeSlots, code: safeSlots.join(''), nextFocus: index };
  }

  if (cleaned.length === 1) {
    safeSlots[index] = cleaned;
    return {
      slots: safeSlots,
      code: safeSlots.join(''),
      nextFocus: Math.min(OTP_LENGTH - 1, index + 1),
    };
  }

  // If the box already contained a digit and the user typed 1 new digit next to it
  // without selecting first, treat it as a single-slot replacement.
  if (prevDigit && cleaned.length === 2 && (cleaned[0] === prevDigit || cleaned[1] === prevDigit)) {
    const replacement = cleaned[0] === prevDigit ? cleaned[1] : cleaned[0];
    safeSlots[index] = replacement;
    return {
      slots: safeSlots,
      code: safeSlots.join(''),
      nextFocus: Math.min(OTP_LENGTH - 1, index + 1),
    };
  }

  // Multi-digit autofill / paste via onChange: spread from `index` rightward.
  const digits = cleaned.slice(0, OTP_LENGTH - index);
  for (let offset = 0; offset < digits.length; offset += 1) {
    safeSlots[index + offset] = digits[offset];
  }
  return {
    slots: safeSlots,
    code: safeSlots.join(''),
    nextFocus: Math.min(OTP_LENGTH - 1, index + digits.length),
  };
}

export function applyOtpPaste(rawText) {
  const digits = String(rawText || '').replace(/\D/g, '').slice(0, OTP_LENGTH);
  if (!digits) return null;
  const slots = Array.from({ length: OTP_LENGTH }, (_, i) => digits[i] || '');
  return {
    slots,
    code: slots.join(''),
    nextFocus: Math.min(OTP_LENGTH - 1, digits.length),
  };
}

export function isOtpComplete(slots) {
  return Array.isArray(slots) && slots.length === OTP_LENGTH && slots.every(d => /^\d$/.test(String(d || '')));
}
