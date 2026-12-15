import { useMemo } from 'react'
import { useCustomerOptionsQuery } from '../api/queries'

/*
 * What applicants are offered, as set by admins (Settings → Workflow). Off until the
 * server answers, so a feature an admin has switched off never flashes up.
 */
const OFF = { helpWithFinishing: false, prefillFromLastLoan: false }

export function useCustomerOptions() {
  const { data } = useCustomerOptionsQuery()
  return useMemo(
    () => (data ? { helpWithFinishing: data.helpWithFinishing === true, prefillFromLastLoan: data.prefillFromLastLoan === true } : OFF),
    [data]
  )
}
