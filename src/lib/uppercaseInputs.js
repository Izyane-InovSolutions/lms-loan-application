/**
 * Letter case of what is typed, applied as it is typed.
 *
 *  - Capitals: the loan application form. Only fields marked `data-uppercase` are
 *    upper-cased: the shared <Input> adds it to every field rendered inside
 *    <UppercaseFields> (components/form/UppercaseFields), which wraps the
 *    application form. A raw <input> or <textarea> can opt in by carrying the
 *    attribute itself, or by sitting inside an element that has it.
 *  - Capital first letters: elsewhere, a field with `autoCapitalize="words"`
 *    (names of people, places and organisations) gets the first letter of each
 *    word capitalised, "john doe" → "John Doe". The rest of each word is left as
 *    typed, so "McDonald" or "ZESCO" stay as they are. The same attribute already
 *    makes phone keyboards start each word with a capital.
 *  - Every other field is left as typed.
 *
 * One capture-phase `input` listener on window rewrites the field's value before
 * React sees the event, so every `onChange` handler receives the converted text
 * without each call site doing it.
 *
 * The value is written through the native prototype setter, not `el.value =`,
 * because React tracks the last value it saw through the instance setter: going
 * around it keeps React's tracker on the old value, so it still notices the
 * change and fires `onChange` with the converted text.
 *
 * Even when marked, these are left alone:
 *  - inputs that are not free text (password, url, number, date, …)
 *  - anything with autocomplete / inputmode of url or password
 *  - read-only and disabled fields
 *  - a field inside an element marked `data-preserve-case`
 */

// Email is included: the backend lowercases addresses when it reads them, so capitals are safe.
// Inside the application form <Input> renders email fields as text so the caret can be kept in
// place (see ui/input).
const TEXT_INPUT_TYPES = new Set(['', 'text', 'search', 'tel', 'email'])
const CASE_SENSITIVE_HINT = /\b(url|password|one-time-code)\b/i

const inputValueSetter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set
const textareaValueSetter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set

const toUpper = (value) => value.toUpperCase()
// A word starts at the beginning, after a space or after a hyphen ("jean-luc" → "Jean-Luc").
const capitaliseWords = (value) => value.replace(/(^|[\s-])(\p{Ll})/gu, (_, before, letter) => before + letter.toUpperCase())

/** The conversion this field gets, or null to leave it as typed. */
function conversionFor(el) {
  if (el instanceof HTMLInputElement) {
    if (!TEXT_INPUT_TYPES.has((el.getAttribute('type') || '').toLowerCase())) return null
  } else if (!(el instanceof HTMLTextAreaElement)) {
    return null
  }
  if (el.readOnly || el.disabled) return null
  if (CASE_SENSITIVE_HINT.test(el.getAttribute('autocomplete') || '')) return null
  if (CASE_SENSITIVE_HINT.test(el.getAttribute('inputmode') || '')) return null
  if (el.closest('[data-preserve-case]')) return null
  if (el.closest('[data-uppercase]')) return toUpper
  if ((el.getAttribute('autocapitalize') || '').toLowerCase() === 'words') return capitaliseWords
  return null
}

/** Converts the field in place, keeping the caret where it was. Returns whether it changed. */
function convertField(el, convert) {
  const value = el.value
  const next = convert(value)
  if (next === value) return false

  const { selectionStart, selectionEnd, selectionDirection } = el
  const setter = el instanceof HTMLTextAreaElement ? textareaValueSetter : inputValueSetter
  setter.call(el, next)

  // Upper-casing can lengthen a string (ß → SS); shift the caret by the difference.
  if (selectionStart != null && el === document.activeElement) {
    const shift = next.length - value.length
    try {
      el.setSelectionRange(selectionStart + shift, selectionEnd + shift, selectionDirection || 'none')
    } catch {
      /* the field type does not support a selection */
    }
  }
  return true
}

let installed = false

export function installUppercaseInputs() {
  if (installed || typeof window === 'undefined') return
  installed = true

  window.addEventListener(
    'input',
    (event) => {
      // Changing the value mid-composition breaks IME input; compositionend handles it.
      if (event.isComposing) return
      const convert = conversionFor(event.target)
      if (convert) convertField(event.target, convert)
    },
    true
  )

  window.addEventListener(
    'compositionend',
    (event) => {
      const el = event.target
      const convert = conversionFor(el)
      // Tell React (and anything else listening) about the new value.
      if (convert && convertField(el, convert)) el.dispatchEvent(new Event('input', { bubbles: true }))
    },
    true
  )
}
