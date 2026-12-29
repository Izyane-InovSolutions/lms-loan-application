import { useCallback, useEffect, useRef, useState } from 'react'

import { NO_PURPOSES, estimateBody } from '../config/loanPurposes'
import { estimateLoan, fetchLoanPurposes, fetchOwnLoans } from '../services/loanPurposesApi'
import { extractApiError } from '../services/applicationsApi'

let cached = null
let pending = null

const load = () => {
  pending ??= fetchLoanPurposes()
    .then((catalog) => {
      cached = { ...NO_PURPOSES, ...catalog, available: true, loaded: true }
      return cached
    })
    .catch(() => {
      // No such feature here, or no answer: the form is the ordinary one. Asked again on the next page.
      pending = null
      return { ...NO_PURPOSES, loaded: true }
    })
  return pending
}

/**
 * What a loan can be for (GET /loan-purposes), fetched once per page load. `loaded` turns true once the answer
 * (or a failure) is in; `available` says that this server has the feature, switched on or not.
 */
export function useLoanPurposes() {
  const [catalog, setCatalog] = useState(cached || { ...NO_PURPOSES, loaded: false })
  useEffect(() => {
    let live = true
    load().then((found) => live && setCatalog(found))
    return () => {
      live = false
    }
  }, [])
  return catalog
}

/**
 * The applicant's own loans, looked up while `wanted`: { status: 'idle' | 'loading' | 'ready' |
 * 'error', loans, message, retry }. The server looks them up by the ID on the saved draft, so
 * `saveDraft` runs first.
 */
export function useOwnLoans(draftToken, wanted, saveDraft) {
  const save = useRef(saveDraft)
  save.current = saveDraft
  const [state, setState] = useState({ status: 'idle', loans: [] })
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    if (!wanted) return undefined
    let live = true
    setState((before) => ({ ...before, status: 'loading' }))
    Promise.resolve(save.current?.())
      .then((token) => fetchOwnLoans(token || draftToken))
      .then((loans) => live && setState({ status: 'ready', loans }))
      .catch((error) => live && setState({ status: 'error', loans: [], message: extractApiError(error) }))
    return () => {
      live = false
    }
  }, [draftToken, wanted, attempt])
  const retry = useCallback(() => setAttempt((count) => count + 1), [])
  return { ...state, retry }
}

/**
 * The server's estimate for what is filled in, asked again shortly after it changes:
 * { status: 'idle' | 'loading' | 'ready' | 'error', data, message }. `data` stays on screen
 * while a new answer is on its way, but only 'ready' is an answer to what is filled in now.
 */
export function useLoanEstimate({ draftToken, wanted, purpose, productId, loanData }) {
  const [state, setState] = useState({ status: 'idle', data: null })
  const key = wanted ? JSON.stringify(estimateBody({ purpose, productId, amount: loanData.amount, tenure: loanData.tenure, income: loanData.income, commitments: loanData.commitments })) : null
  useEffect(() => {
    if (!key) {
      setState({ status: 'idle', data: null })
      return undefined
    }
    let live = true
    setState((before) => ({ status: 'loading', data: before.data }))
    const timer = setTimeout(() => {
      estimateLoan(draftToken, JSON.parse(key))
        .then((data) => live && setState({ status: 'ready', data, key }))
        .catch((error) => live && setState({ status: 'error', data: null, message: extractApiError(error), key }))
    }, 350)
    return () => {
      live = false
      clearTimeout(timer)
    }
  }, [key, draftToken])
  // Between a change and the effect that asks about it, the old answer isn't an answer.
  return key && state.key && state.key !== key ? { ...state, status: 'loading' } : state
}
