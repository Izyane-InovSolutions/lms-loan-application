import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '../src/shared/api/client.js'

const ok = (data, status = 200) => ({ ok: status < 400, status, json: async () => data })

let realFetch
beforeEach(() => {
  realFetch = globalThis.fetch
})
afterEach(() => {
  globalThis.fetch = realFetch
})

describe('api client', () => {
  it('sends JSON with the same-origin cookie and returns the body', async () => {
    globalThis.fetch = vi.fn().mockResolvedValue(ok({ id: 1 }))
    const data = await api('/things', { method: 'POST', body: { a: 1 } })
    expect(data).toEqual({ id: 1 })
    const [url, init] = globalThis.fetch.mock.calls[0]
    expect(url).toBe('/api/v1/things')
    expect(init.method).toBe('POST')
    expect(init.credentials).toBe('same-origin')
    expect(init.headers['Content-Type']).toBe('application/json')
    expect(init.body).toBe('{"a":1}')
  })

  it('sends FormData as is, without a Content-Type', async () => {
    globalThis.fetch = vi.fn().mockResolvedValue(ok({}))
    const form = new FormData()
    form.append('file', 'x')
    await api('/upload', { method: 'POST', body: form })
    const [, init] = globalThis.fetch.mock.calls[0]
    expect(init.body).toBe(form)
    expect(init.headers?.['Content-Type']).toBeUndefined()
  })

  it('adds a bearer token when given one', async () => {
    globalThis.fetch = vi.fn().mockResolvedValue(ok({}))
    await api('/me', { token: 't1' })
    expect(globalThis.fetch.mock.calls[0][1].headers.Authorization).toBe('Bearer t1')
  })

  it('uses another base path when given one', async () => {
    globalThis.fetch = vi.fn().mockResolvedValue(ok({}))
    await api('/draft', { base: '/api' })
    expect(globalThis.fetch.mock.calls[0][0]).toBe('/api/draft')
  })

  it('turns a server refusal into an error with status, code, message, errors and data', async () => {
    const body = { code: 'invalid_terms', message: 'Bad terms', errors: { amount: 'Too high' } }
    globalThis.fetch = vi.fn().mockResolvedValue(ok(body, 422))
    await expect(api('/x')).rejects.toMatchObject({
      status: 422,
      code: 'invalid_terms',
      message: 'Bad terms',
      errors: { amount: 'Too high' },
      data: body,
    })
  })

  it('reports an unreachable server as status 0, code network, with the existing message', async () => {
    globalThis.fetch = vi.fn().mockRejectedValue(new TypeError('Failed to fetch'))
    await expect(api('/x')).rejects.toMatchObject({
      status: 0,
      code: 'network',
      message: 'We couldn’t reach the server. Check your connection and try again.',
    })
  })

  it('times out a request the server never answers as status 0, code timeout', async () => {
    globalThis.fetch = vi.fn(
      (_url, { signal }) =>
        new Promise((_resolve, reject) => {
          signal.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')))
        }),
    )
    await expect(api('/slow', { timeout: 50 })).rejects.toMatchObject({
      status: 0,
      code: 'timeout',
      message: 'The server took too long to respond. Please try again.',
    })
  })

  it('rethrows the caller’s own abort unchanged', async () => {
    globalThis.fetch = vi.fn(
      (_url, { signal }) =>
        new Promise((_resolve, reject) => {
          signal.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')))
        }),
    )
    const controller = new AbortController()
    const pending = api('/slow', { signal: controller.signal, timeout: 5000 })
    controller.abort()
    await expect(pending).rejects.toMatchObject({ name: 'AbortError' })
    await expect(pending).rejects.not.toHaveProperty('code', 'timeout')
  })

  const hangingBody = (signal) =>
    new Promise((_resolve, reject) => {
      signal.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')))
    })

  it('times out while the body is being read, instead of returning an empty body', async () => {
    globalThis.fetch = vi.fn(async (_url, { signal }) => ({ ok: true, status: 200, json: () => hangingBody(signal) }))
    await expect(api('/slow-body', { timeout: 50 })).rejects.toMatchObject({
      status: 0,
      code: 'timeout',
      message: 'The server took too long to respond. Please try again.',
    })
  })

  it('rethrows the caller’s abort during the body read', async () => {
    globalThis.fetch = vi.fn(async (_url, { signal }) => ({ ok: true, status: 200, json: () => hangingBody(signal) }))
    const controller = new AbortController()
    const pending = api('/slow-body', { signal: controller.signal, timeout: 5000 })
    setTimeout(() => controller.abort(), 10)
    await expect(pending).rejects.toMatchObject({ name: 'AbortError' })
  })
})
