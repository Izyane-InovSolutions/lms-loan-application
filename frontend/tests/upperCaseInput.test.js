import { describe, expect, it } from 'vitest'
import {
  capitaliseWords,
  caretAfter,
  conversionFor,
  convertField,
  installUpperCaseInput,
  toUpperCase,
} from '../src/shared/lib/upperCaseInput.js'

// A stand-in for a form field: the unit tests run in Node, without a DOM. `inside` lists the
// marker attributes found on the field or an element around it.
function field({ tag = 'INPUT', type, inside = [], attrs = {}, value = '', selection = [value.length, value.length], ...rest } = {}) {
  const el = {
    tagName: tag,
    type,
    value,
    selectionStart: selection[0],
    selectionEnd: selection[1],
    closest: (selector) => (inside.some((name) => selector === `[${name}]`) ? {} : null),
    getAttribute: (name) => attrs[name] ?? null,
    setSelectionRange(start, end) {
      el.selectionStart = start
      el.selectionEnd = end
    },
    ...rest,
  }
  return el
}

const inForm = (options = {}) => field({ inside: ['data-uppercase'], ...options })
const nameField = (options = {}) => field({ attrs: { autocapitalize: 'words' }, ...options })

describe('conversionFor', () => {
  it('upper-cases text fields of the application form, emails included', () => {
    for (const type of [undefined, 'text', 'search', 'tel', 'email']) {
      expect(conversionFor(inForm({ type })), type).toBe(toUpperCase)
    }
    expect(conversionFor(inForm({ tag: 'TEXTAREA' }))).toBe(toUpperCase)
  })

  it('capitalises the words of name fields outside the application form', () => {
    expect(conversionFor(nameField({ type: 'text' }))).toBe(capitaliseWords)
    expect(conversionFor(nameField({ type: 'text', attrs: { autocapitalize: 'WORDS' } }))).toBe(capitaliseWords)
  })

  it('upper-cases a name field inside the application form', () => {
    expect(conversionFor(inForm({ type: 'text', attrs: { autocapitalize: 'words' } }))).toBe(toUpperCase)
  })

  it('leaves every other field as typed, sign-in forms included', () => {
    expect(conversionFor(field({ type: 'text' }))).toBe(null)
    expect(conversionFor(field({ type: 'email' }))).toBe(null)
    expect(conversionFor(field({ tag: 'TEXTAREA' }))).toBe(null)
    expect(conversionFor(field({ type: 'text', attrs: { autocapitalize: 'sentences' } }))).toBe(null)
  })

  it('leaves passwords, numbers, dates and other controls as typed, even in the form', () => {
    for (const type of ['password', 'number', 'date', 'time', 'url', 'checkbox', 'radio', 'file', 'color']) {
      expect(conversionFor(inForm({ type })), type).toBe(null)
    }
    expect(conversionFor(inForm({ tag: 'SELECT' }))).toBe(null)
    expect(conversionFor(null)).toBe(null)
  })

  it('leaves one-time codes, URLs and passwords named by autocomplete or inputmode as typed', () => {
    expect(conversionFor(inForm({ type: 'text', attrs: { autocomplete: 'one-time-code' } }))).toBe(null)
    expect(conversionFor(inForm({ type: 'text', attrs: { inputmode: 'url' } }))).toBe(null)
    expect(conversionFor(inForm({ type: 'text', attrs: { autocomplete: 'current-password' } }))).toBe(null)
  })

  it('leaves read-only, disabled and preserve-case fields as they are', () => {
    expect(conversionFor(inForm({ type: 'text', readOnly: true }))).toBe(null)
    expect(conversionFor(inForm({ type: 'text', disabled: true }))).toBe(null)
    expect(conversionFor(inForm({ type: 'text', inside: ['data-uppercase', 'data-preserve-case'] }))).toBe(null)
    expect(conversionFor(nameField({ type: 'text', inside: ['data-preserve-case'] }))).toBe(null)
  })
})

describe('capitaliseWords', () => {
  it('capitalises the first letter of each word and leaves the rest as typed', () => {
    expect(capitaliseWords('john doe')).toBe('John Doe')
    expect(capitaliseWords('new york')).toBe('New York')
    expect(capitaliseWords('mary mcDonald of ZESCO')).toBe('Mary McDonald Of ZESCO')
  })

  it('starts a word after a hyphen or any space', () => {
    expect(capitaliseWords('jean-luc  banda\tmwale')).toBe('Jean-Luc  Banda\tMwale')
    expect(capitaliseWords('plot 12, cairo road')).toBe('Plot 12, Cairo Road')
  })
})

describe('caretAfter', () => {
  it('keeps the caret where it was when the length is unchanged', () => {
    expect(caretAfter('chipo', 'CHIPO', 2)).toBe(2)
    expect(caretAfter('john doe', 'John Doe', 4, capitaliseWords)).toBe(4)
  })

  it('moves past the extra letters when upper-casing lengthens the text', () => {
    // "straße" → "STRASSE": a caret before the "e" stays before it.
    expect(caretAfter('straße', 'STRASSE', 5)).toBe(6)
    expect(caretAfter('ßa', 'SSA', 0)).toBe(0)
    expect(caretAfter('aß', 'ASS', 1)).toBe(1)
  })

  it('passes an unknown caret through', () => {
    expect(caretAfter('a', 'A', null)).toBe(null)
  })
})

describe('convertField', () => {
  it('converts the value and keeps the selection', () => {
    const el = inForm({ type: 'text', value: 'mwale road', selection: [2, 5] })
    expect(convertField(el, toUpperCase)).toBe(true)
    expect(el.value).toBe('MWALE ROAD')
    expect([el.selectionStart, el.selectionEnd]).toEqual([2, 5])

    const name = nameField({ type: 'text', value: 'john doe', selection: [1, 1] })
    expect(convertField(name, capitaliseWords)).toBe(true)
    expect(name.value).toBe('John Doe')
    expect([name.selectionStart, name.selectionEnd]).toEqual([1, 1])
  })

  it('does nothing when the value is already converted', () => {
    const el = inForm({ type: 'text', value: 'NRC 123456/10/1' })
    expect(convertField(el, toUpperCase)).toBe(false)
    expect(el.value).toBe('NRC 123456/10/1')
  })
})

describe('installUpperCaseInput', () => {
  function fakeDocument() {
    const listeners = {}
    return {
      listeners,
      addEventListener: (type, fn, capture) => (listeners[type] = { fn, capture }),
      removeEventListener: (type) => delete listeners[type],
    }
  }

  it('listens to input in the capture phase, ahead of React on #root', () => {
    const doc = fakeDocument()
    const remove = installUpperCaseInput(doc)
    expect(doc.listeners.input.capture).toBe(true)
    const type = (el) => doc.listeners.input.fn({ target: el, isComposing: false })

    const applicant = inForm({ type: 'text', value: 'chipo' })
    type(applicant)
    expect(applicant.value).toBe('CHIPO')

    const staff = nameField({ type: 'text', value: 'john doe' })
    type(staff)
    expect(staff.value).toBe('John Doe')

    const note = field({ type: 'text', value: 'paper copy received' })
    type(note)
    expect(note.value).toBe('paper copy received')

    const password = inForm({ type: 'password', value: 'secret' })
    type(password)
    expect(password.value).toBe('secret')

    remove()
    expect(doc.listeners.input).toBeUndefined()
  })

  it('waits for a composition to finish', () => {
    const doc = fakeDocument()
    installUpperCaseInput(doc)
    const el = inForm({ type: 'text', value: 'é' })
    doc.listeners.input.fn({ target: el, isComposing: true })
    expect(el.value).toBe('é')
  })

  it('does nothing without a document', () => {
    expect(() => installUpperCaseInput(undefined)()).not.toThrow()
  })
})
