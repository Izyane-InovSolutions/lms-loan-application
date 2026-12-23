/*
 * Everything typed into a text field is kept in capital letters, across the whole app.
 *
 * One capture-phase `input` listener on the document upper-cases the field's value before React
 * (whose listeners sit on #root, below the document) reads it, so each onChange, the form state
 * and the request payload all see capitals without any field opting in.
 *
 * Upper-cased: <textarea> and <input> of type text (the default), search and tel.
 * Left as typed: password, email (the backend lower-cases it), number, date and every other type;
 * read-only and disabled fields; and anything inside an element carrying PRESERVE_CASE, for
 * values that break when their case changes (URLs, API usernames, header names, JSON, hex colours).
 */

export const PRESERVE_CASE = 'data-preserve-case'

const UPPER_CASED_TYPES = new Set(['text', 'search', 'tel'])

/** Whether a field's typed value should be upper-cased. */
export function shouldUpperCase(el) {
  if (!el || el.readOnly || el.disabled) return false
  const tag = String(el.tagName || '').toUpperCase()
  if (tag === 'TEXTAREA') return !preservesCase(el)
  if (tag !== 'INPUT') return false
  // A missing or unknown type attribute reads back as "text".
  return UPPER_CASED_TYPES.has(String(el.type || 'text').toLowerCase()) && !preservesCase(el)
}

function preservesCase(el) {
  return typeof el.closest === 'function' && el.closest(`[${PRESERVE_CASE}]`) !== null
}

/**
 * Where the caret goes once `before` becomes `after`. Upper-casing can lengthen text (ß → SS), so
 * the caret goes after the upper-cased text that was in front of it.
 */
export function caretAfterUpperCase(before, after, caret) {
  if (caret == null) return null
  if (before.length === after.length) return caret
  return Math.min(after.length, before.slice(0, caret).toUpperCase().length)
}

/**
 * Sets the value through the prototype's setter, not the element's own: React tracks the value
 * an element last had by wrapping that own setter, and must still see the change to fire onChange.
 */
function setNativeValue(el, value) {
  const proto = Object.getPrototypeOf(el)
  const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set
  if (setter) setter.call(el, value)
  else el.value = value
}

/** Upper-cases one field in place, keeping the caret and selection where the user had them. */
export function upperCaseField(el) {
  const before = String(el.value ?? '')
  const after = before.toUpperCase()
  if (after === before) return false
  let start = null
  let end = null
  try {
    start = el.selectionStart
    end = el.selectionEnd
  } catch {
    // Some input types throw on selection access; the caret is simply not restored.
  }
  setNativeValue(el, after)
  if (start != null && end != null && typeof el.setSelectionRange === 'function') {
    try {
      el.setSelectionRange(caretAfterUpperCase(before, after, start), caretAfterUpperCase(before, after, end))
    } catch {
      // As above.
    }
  }
  return true
}

/** Installs the listeners once. Returns a function that removes them. */
export function installUpperCaseInput(doc = globalThis.document) {
  if (!doc || typeof doc.addEventListener !== 'function') return () => {}

  const onInput = (event) => {
    // Mid-composition (an IME or a dead key), changing the value would break what is being composed;
    // compositionend handles it once the text is final.
    if (event.isComposing) return
    const el = event.target
    if (shouldUpperCase(el)) upperCaseField(el)
  }

  const onCompositionEnd = (event) => {
    const el = event.target
    if (shouldUpperCase(el) && upperCaseField(el)) {
      // The composition's last input event has already gone by: send one more so onChange sees capitals.
      el.dispatchEvent(new Event('input', { bubbles: true }))
    }
  }

  doc.addEventListener('input', onInput, true)
  doc.addEventListener('compositionend', onCompositionEnd, true)
  return () => {
    doc.removeEventListener('input', onInput, true)
    doc.removeEventListener('compositionend', onCompositionEnd, true)
  }
}
