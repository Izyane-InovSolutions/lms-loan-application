import { describe, expect, it } from 'vitest'
import { caretAfterUpperCase, installUpperCaseInput, shouldUpperCase, upperCaseField } from '../src/shared/lib/upperCaseInput.js'

// A stand-in for a form field: the unit tests run in Node, without a DOM.
function field({ tag = 'INPUT', type, preserved = false, value = '', selection = [value.length, value.length], ...rest } = {}) {
  const el = {
    tagName: tag,
    type,
    value,
    selectionStart: selection[0],
    selectionEnd: selection[1],
    closest: (selector) => (preserved && selector === '[data-preserve-case]' ? {} : null),
    setSelectionRange(start, end) {
      el.selectionStart = start
      el.selectionEnd = end
    },
    ...rest,
  }
  return el
}

describe('shouldUpperCase', () => {
  it('takes text, search and tel inputs, inputs without a type, and textareas', () => {
    expect(shouldUpperCase(field({ type: 'text' }))).toBe(true)
    expect(shouldUpperCase(field({ type: 'search' }))).toBe(true)
    expect(shouldUpperCase(field({ type: 'tel' }))).toBe(true)
    expect(shouldUpperCase(field({}))).toBe(true)
    expect(shouldUpperCase(field({ tag: 'TEXTAREA' }))).toBe(true)
  })

  it('leaves passwords, emails, numbers, dates and other controls as typed', () => {
    for (const type of ['password', 'email', 'number', 'date', 'time', 'url', 'checkbox', 'radio', 'file', 'color']) {
      expect(shouldUpperCase(field({ type })), type).toBe(false)
    }
    expect(shouldUpperCase(field({ tag: 'SELECT' }))).toBe(false)
    expect(shouldUpperCase(null)).toBe(false)
  })

  it('leaves read-only, disabled and preserve-case fields as they are', () => {
    expect(shouldUpperCase(field({ type: 'text', readOnly: true }))).toBe(false)
    expect(shouldUpperCase(field({ type: 'text', disabled: true }))).toBe(false)
    expect(shouldUpperCase(field({ type: 'text', preserved: true }))).toBe(false)
    expect(shouldUpperCase(field({ tag: 'TEXTAREA', preserved: true }))).toBe(false)
  })
})

describe('caretAfterUpperCase', () => {
  it('keeps the caret where it was when the length is unchanged', () => {
    expect(caretAfterUpperCase('chipo', 'CHIPO', 2)).toBe(2)
  })

  it('moves past the extra letters when upper-casing lengthens the text', () => {
    // "straße" → "STRASSE": a caret before the "e" stays before it.
    expect(caretAfterUpperCase('straße', 'STRASSE', 5)).toBe(6)
    expect(caretAfterUpperCase('ßa', 'SSA', 0)).toBe(0)
    expect(caretAfterUpperCase('aß', 'ASS', 1)).toBe(1)
  })

  it('passes an unknown caret through', () => {
    expect(caretAfterUpperCase('a', 'A', null)).toBe(null)
  })
})

describe('upperCaseField', () => {
  it('upper-cases the value and keeps the selection', () => {
    const el = field({ type: 'text', value: 'mwale road', selection: [2, 5] })
    expect(upperCaseField(el)).toBe(true)
    expect(el.value).toBe('MWALE ROAD')
    expect([el.selectionStart, el.selectionEnd]).toEqual([2, 5])
  })

  it('does nothing when the value is already in capitals', () => {
    const el = field({ type: 'text', value: 'NRC 123456/10/1' })
    expect(upperCaseField(el)).toBe(false)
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

    const el = field({ type: 'text', value: 'chipo' })
    doc.listeners.input.fn({ target: el, isComposing: false })
    expect(el.value).toBe('CHIPO')

    const password = field({ type: 'password', value: 'secret' })
    doc.listeners.input.fn({ target: password, isComposing: false })
    expect(password.value).toBe('secret')

    remove()
    expect(doc.listeners.input).toBeUndefined()
  })

  it('waits for a composition to finish', () => {
    const doc = fakeDocument()
    installUpperCaseInput(doc)
    const el = field({ type: 'text', value: 'é' })
    doc.listeners.input.fn({ target: el, isComposing: true })
    expect(el.value).toBe('é')
  })

  it('does nothing without a document', () => {
    expect(() => installUpperCaseInput(undefined)()).not.toThrow()
  })
})
