import { useCallback } from 'react'

import { hasPermission } from '@/domain/roles'
import { useObligationWrite, useObligationsQuery } from '../api'

const READERS = ['cases.work', 'obligations.verify', 'cases.decide', 'cases.disburse']

/**
 * A case’s loans to settle and reported accounts: { status, view, message, reload, write }.
 *
 * 'absent' is a server without this feature, or a case this person can't read it for: the case
 * page then looks as it always did. Any other failure is shown, because a case whose payments
 * depend on this must not look like an ordinary one.
 */
export function useObligations({ applicationId, user, version }) {
  const reads = READERS.some((permission) => hasPermission(user, permission))
  const query = useObligationsQuery(applicationId, version, reads)
  const { mutateAsync: write } = useObligationWrite(applicationId, version)
  const { refetch } = query
  const reload = useCallback(() => refetch(), [refetch])
  // Data first: a failed read again keeps the view on screen.
  const state = query.data
    ? { status: 'ready', view: query.data }
    : query.isError
      ? [403, 404].includes(query.error.status)
        ? { status: 'absent', view: null }
        : { status: 'error', view: null, message: query.error.message }
      : { status: 'loading', view: null }
  return { ...state, status: reads ? state.status : 'absent', reload, write }
}
