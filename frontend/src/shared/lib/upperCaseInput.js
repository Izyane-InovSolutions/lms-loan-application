/*
 * The letter case of what is typed, applied as it is typed.
 *
 *  - Capitals: the loan application form. A field marked UPPERCASE is upper-cased: the shared
 *    <Input> adds it to every field rendered inside <UppercaseFields> (shared/form/UppercaseFields),
 *    which wraps the apply page. A raw <input> or <textarea> can opt in by carrying the attribute
 *    itself, or by sitting inside an element that has it.
 *  - Capital first letters: elsewhere, a field with autoCapitalize="words" (names of people, places
 *    and organisations) gets the first letter of each word capitalised, "john doe" → "John Doe".
 *    The rest of each word is left as typed, so "McDonald" or "ZESCO" stay as they are. The same
 *    attribute already makes phone keyboards start each word with a capital.
 *  - Every other field (sign-in, admin, settings, …) is left as typed.
 *
 * One capture-phase `input` listener on the document converts the field's value before React
 * (whose listeners sit on #root, below the document) reads it, so each onChange, the form state
 * and the request payload all see the converted text without each call site doing it.
 *
 * Even when marked, these are left alone: password, url, number, date and every other non-text
 * type; fields whose autocomplete or inputmode is a URL, password or one-time code; read-only and
 * disabled fields; and anything inside an element carrying PRESERVE_CASE.
 */

export const UPPERCASE = 'data-uppercase'
export const PRESERVE_CASE = 'data-preserve-case'

// Email is included: the backend lower-cases addresses when it reads them, so capitals are safe.
// Inside the application form <Input> renders email fields as text, so the caret can be kept in
// place (browsers give no caret position on type="email").
const TEXT_TYPES = new Set(['text', 'search', 'tel', 'email'])
const CASE_SENSITIVE_HINT = /\b(url|password|one-time-code)\b/i

/** "chipo mwale" → "CHIPO MWALE". */
export const toUpperCase = (value) => value.toUpperCase()

/** "john doe" → "John Doe": the first letter of each word, after a space or a hyphen. */
export const capitaliseWords = (value) => value.replace(/(^|[\s-])(\p{Ll})/gu, (_, before, letter) => before + letter.toUpperCase())

const attribute = (el, name) => (typeof el.getAttribute === 'function' ? el.getAttribute(name) || '' : '')
const within = (el, name) => typeof el.closest === 'function' && el.closest(`[${name}]`) !== null

/** The conversion a field's typed value gets, or null to leave it as typed. */
export function conversionFor(el) {
  if (!el || el.readOnly || el.disabled) return null
  const tag = String(el.tagName || '').toUpperCase()
  // A missing or unknown type attribute reads back as "text".
  if (tag === 'INPUT') {
    if (!TEXT_TYPES.has(String(el.type || 'text').toLowerCase())) return null
  } else if (tag !== 'TEXTAREA') {
    return null
  }
  if (CASE_SENSITIVE_HINT.test(attribute(el, 'autocomplete')) || CASE_SENSITIVE_HINT.test(attribute(el, 'inputmode'))) return null
  if (within(el, PRESERVE_CASE)) return null
  if (within(el, UPPERCASE)) return toUpperCase
  if (attribute(el, 'autocapitalize').toLowerCase() === 'words') return capitaliseWords
  return null
}

/**
 * Where the caret goes once `before` is converted. Upper-casing can lengthen text (ß → SS), so the
 * caret goes after the converted text that was in front of it.
 */
export function caretAfter(before, after, caret, convert = toUpperCase) {
  if (caret == null) return null
  if (before.length === after.length) return caret
  return Math.min(after.length, convert(before.slice(0, caret)).length)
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

/** Converts one field in place, keeping the caret and selection where the user had them. */
export function convertField(el, convert) {
  const before = String(el.value ?? '')
  const after = convert(before)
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
      el.setSelectionRange(caretAfter(before, after, start, convert), caretAfter(before, after, end, convert))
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
    const convert = conversionFor(event.target)
    if (convert) convertField(event.target, convert)
  }

  const onCompositionEnd = (event) => {
    const el = event.target
    const convert = conversionFor(el)
    if (convert && convertField(el, convert)) {
      // The composition's last input event has already gone by: send one more so onChange sees it.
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
