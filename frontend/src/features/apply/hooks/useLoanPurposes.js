import { useEffect, useMemo, useRef, useState } from 'react'

import { NO_PURPOSES, estimateBody } from '@/domain/loanPurposes'
import { extractApiError } from '../api/applicationsApi'
import { useLoanEstimateQuery, useLoanPurposesQuery, useOwnLoansQuery } from '../api/queries'

/**
 * What a loan can be for (GET /loan-purposes), fetched once per page load. `loaded` turns true once the answer
 * (or a failure) is in; `available` says that this server has the feature, switched on or not.
 */
export function useLoanPurposes() {
  const { data, isError } = useLoanPurposesQuery()
  return useMemo(() => {
    if (data) return { ...NO_PURPOSES, ...data, available: true, loaded: true }
    // No such feature here, or no answer: the form is the ordinary one. Asked again on the next page.
    return { ...NO_PURPOSES, loaded: isError }
  }, [data, isError])
}

/**
 * The applicant's own loans, looked up while `wanted`: { status: 'idle' | 'loading' | 'ready' |
 * 'error', loans, message, retry }. The server looks them up by the ID on the saved draft, so
 * `saveDraft` runs first.
 */
export function useOwnLoans(draftToken, wanted, saveDraft) {
  const save = useRef(saveDraft)
  save.current = saveDraft
  const query = useOwnLoansQuery(draftToken, wanted, () => save.current?.())
  const { refetch } = query
  const retry = useMemo(() => () => refetch(), [refetch])
  if (query.isFetching) return { status: 'loading', loans: query.data ?? [], retry }
  if (query.isError) return { status: 'error', loans: [], message: extractApiError(query.error), retry }
  if (query.data) return { status: 'ready', loans: query.data, retry }
  return { status: 'idle', loans: [], retry }
}

/**
 * The server's estimate for what is filled in, asked again shortly after it changes:
 * { status: 'idle' | 'loading' | 'ready' | 'error', data, message }. `data` stays on screen
 * while a new answer is on its way, but only 'ready' is an answer to what is filled in now.
 */
export function useLoanEstimate({ draftToken, wanted, purpose, productId, loanData }) {
  const key = wanted ? JSON.stringify(estimateBody({ purpose, productId, amount: loanData.amount, tenure: loanData.tenure, income: loanData.income, commitments: loanData.commitments })) : null
  // Asked once the figures have been still for a moment.
  const [asked, setAsked] = useState(null)
  useEffect(() => {
    const timer = setTimeout(() => setAsked(key), 350)
    return () => clearTimeout(timer)
  }, [key])
  const query = useLoanEstimateQuery(draftToken, key && asked === key ? key : null)
  if (!key) return { status: 'idle', data: null }
  // Between a change and the answer to it, the old answer isn't an answer.
  if (asked !== key || query.isFetching || query.isPlaceholderData) return { status: 'loading', data: query.data ?? null }
  if (query.isError) return { status: 'error', data: null, message: extractApiError(query.error) }
  if (query.data) return { status: 'ready', data: query.data }
  return { status: 'loading', data: null }
}
