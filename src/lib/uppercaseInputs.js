/**
 * Everything typed into a free-text field across the app is stored in capitals.
 *
 * One capture-phase `input` listener on window rewrites the field's value to
 * upper case before React (or a plain form) sees the event, so every
 * `onChange` handler, form library and FormData read receives capitals without
 * each call site doing it.
 *
 * The value is written through the native prototype setter, not `el.value =`,
 * because React tracks the last value it saw through the instance setter: going
 * around it keeps React's tracker on the old value, so it still notices the
 * change and fires `onChange` with the upper-cased text.
 *
 * Left alone, because their exact case matters:
 *  - inputs that are not free text (password, email, url, number, date, …)
 *  - anything with autocomplete / inputmode of email, url, username or password
 *  - read-only and disabled fields
 *  - any field inside an element marked `data-preserve-case` (integration
 *    credentials, URLs, template placeholders, colour codes, ids)
 */

const TEXT_INPUT_TYPES = new Set(['', 'text', 'search', 'tel'])
const CASE_SENSITIVE_HINT = /\b(email|url|username|password|one-time-code)\b/i

const inputValueSetter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set
const textareaValueSetter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set

function shouldUppercase(el) {
  if (el instanceof HTMLInputElement) {
    if (!TEXT_INPUT_TYPES.has((el.getAttribute('type') || '').toLowerCase())) return false
  } else if (!(el instanceof HTMLTextAreaElement)) {
    return false
  }
  if (el.readOnly || el.disabled) return false
  if (CASE_SENSITIVE_HINT.test(el.getAttribute('autocomplete') || '')) return false
  if (CASE_SENSITIVE_HINT.test(el.getAttribute('inputmode') || '')) return false
  if (el.closest('[data-preserve-case]')) return false
  return true
}

/** Upper-cases the field in place, keeping the caret where it was. Returns whether it changed. */
function uppercaseField(el) {
  const value = el.value
  const upper = value.toUpperCase()
  if (upper === value) return false

  const { selectionStart, selectionEnd, selectionDirection } = el
  const setter = el instanceof HTMLTextAreaElement ? textareaValueSetter : inputValueSetter
  setter.call(el, upper)

  // toUpperCase can lengthen a string (ß → SS); shift the caret by the difference.
  if (selectionStart != null && el === document.activeElement) {
    const shift = upper.length - value.length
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
      const el = event.target
      // Changing the value mid-composition breaks IME input; compositionend handles it.
      if (event.isComposing || !shouldUppercase(el)) return
      uppercaseField(el)
    },
    true
  )

  window.addEventListener(
    'compositionend',
    (event) => {
      const el = event.target
      if (!shouldUppercase(el)) return
      // Tell React (and anything else listening) about the new value.
      if (uppercaseField(el)) el.dispatchEvent(new Event('input', { bubbles: true }))
    },
    true
  )
}
