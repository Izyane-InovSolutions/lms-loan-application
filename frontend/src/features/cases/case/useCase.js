import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { hasPermission } from '@/domain/roles'
import { useAssignees, useCaseAction, useCaseQuery, useCaseUpload, useCaseWrite, useRefreshCase } from '../api'
import { caseOwnership } from './ownership'
import { allowsCreditCheck } from '@/domain/consent'
import { heldForPartner, mayActOnHeldCase } from '@/domain/partners'
import { CRB_FRESH_HOURS } from './caseTabs'
import { useObligations } from './useObligations'

export function useCase(id, user, notify) {
  const query = useCaseQuery(id)
  // Data first: a failed background read keeps the case on screen.
  const state = useMemo(() => {
    if (query.data) return { status: 'ready', ...query.data }
    if (query.isError) return { status: 'error', message: query.error.message, code: query.error.code }
    return { status: 'loading' }
  }, [query.data, query.isError, query.error])
  const refresh = useRefreshCase(id)
  const { mutateAsync: runAction } = useCaseAction(id)
  const { mutateAsync: write } = useCaseWrite(id)
  const { mutateAsync: sendFile } = useCaseUpload(id)
  // The tab picked; null opens the one for the stage's own work (caseTabs).
  const [tab, setTab] = useState(null)
  const [documentId, setDocumentId] = useState(null)
  const tabs = useRef(null)
  const [dialog, setDialog] = useState(null)
  // The case just moved to a stage this person doesn't work: { stage, roles, closed }, for the "Done" dialog.
  const [handoff, setHandoff] = useState(null)
  // Counted up by the summary's "Enter the figure", which opens the figures for editing.
  const [figureRequest, setFigureRequest] = useState(0)

  // Held for its partner (pre-screening, then waiting for the partner): read-only here, but
  // for notes, unless this is a system administrator (src/domain/partners.js).
  const held = state.status === 'ready' && heldForPartner(state.application) && !mayActOnHeldCase(user)
  // What this person's role lets them do here (Team → Roles); the server checks each again.
  // A case at a stage this role doesn't work on (one it worked on before) opens read-only: the server refuses
  // changes to it, so only what it still allows stays: withdraw, record acceptance, assign, add a note, log a
  // field visit, add a document, the LMS.
  const readOnly = state.status === 'ready' && state.workflow?.readOnly === true
  // Changing the case is for whoever holds it at this stage (ownership.js; the server checks
  // too): until they take it, only taking it, notes and comments, and a colleague's four-eyes decision.
  const legalOnly = hasPermission(user, 'legal.verify') && !hasPermission(user, 'cases.work')
  const holds = state.status === 'ready' && caseOwnership(state.application, state.workflow, user.id, { admin: user.role === 'admin', legalOnly }).ownerMay
  const may = useMemo(
    () => ({
      // Taking the case is open before holding it; the work itself waits for that.
      take: !held && !readOnly && hasPermission(user, 'cases.work'),
      work: !held && !readOnly && holds && hasPermission(user, 'cases.work'),
      assign: !held && hasPermission(user, 'cases.assign'),
      recommend: !held && !readOnly && hasPermission(user, 'cases.recommend'),
      decide: !held && !readOnly && hasPermission(user, 'cases.decide'),
      disburse: !held && !readOnly && holds && hasPermission(user, 'cases.disburse'),
      // Reading the AI review doesn't change anything, so it stays on a read-only case.
      view: !held && (hasPermission(user, 'cases.work') || hasPermission(user, 'cases.decide')),
      lms: !held && hasPermission(user, 'cases.disburse'),
      record: !held && holds && hasPermission(user, 'offers.record'),
      // The agent who brought the case in may still withdraw it for the customer.
      withdrawOwn: !held && hasPermission(user, 'offers.record'),
      note: hasPermission(user, 'applications.note'),
      admin: user.role === 'admin',
      upload: hasPermission(user, 'applications.note'),
      verify: !held && !readOnly && holds && hasPermission(user, 'legal.verify'),
      // A legal officer takes the legal checks (not the case) before verifying.
      takeLegal: !held && !readOnly && legalOnly && !holds,
    }),
    [user, held, readOnly, holds, legalOnly]
  )
  // A case that moves to another stage opens on that stage's own tab again.
  const stageKey = state.status === 'ready' ? `${state.application.id}:${state.workflow?.state?.id || ''}` : null
  useEffect(() => {
    setTab(null)
  }, [stageKey])
  // Asked again whenever the case moves on: each stage has its own people.
  const caseKey = state.status === 'ready' ? `${state.application.id}:${state.application.state}:${state.application.version}` : null
  // Who the case can be assigned to at its stage ({ stage, people }); null until loaded.
  const assignees = useAssignees(id, caseKey, may.assign).data ?? null
  // The loans this one settles and the accounts it has to clear, read again whenever the case moves on.
  const obligations = useObligations({ applicationId: id, user, version: caseKey })

  /** Posts a workflow action against the version on screen; a stale screen is read again (useCaseAction). */
  const act = useCallback(
    async (name, payload = {}, message) => {
      const data = await runAction({ action: name, version: state.application.version, ...payload })
      // Moved on to a stage they don't work (or closed): say it's done and offer the way back, rather than leave them on a read-only page.
      const before = state.workflow
      const after = data.workflow
      if (before && after && !before.readOnly && after.readOnly && after.state?.id !== before.state?.id) {
        setHandoff({ stage: after.state.label, roles: after.state.roles || [], closed: after.state.type === 'final' })
      } else if (message) notify(message)
    },
    [runAction, state, notify]
  )

  const post = useCallback(
    async (path, body, message) => {
      await write({ method: 'POST', path, body })
      if (message) notify(message)
    },
    [write, notify]
  )
  const put = useCallback(
    async (path, body, message) => {
      const data = await write({ method: 'PUT', path, body })
      if (message) notify(typeof message === 'function' ? message(data) : message)
    },
    [write, notify]
  )
  // A file to the case (multipart, as the staff document upload sends), answered with the case.
  const upload = useCallback(
    async (path, form, message) => {
      await sendFile({ path, form })
      if (message) notify(message)
    },
    [sendFile, notify]
  )

  const [crbPull, setCrbPull] = useState({ status: 'idle' })
  const pullCrb = useCallback(
    async (message) => {
      setCrbPull({ status: 'pulling' })
      try {
        await post('/crb', {}, message)
        setCrbPull({ status: 'idle' })
      } catch (error) {
        // Another officer (or tab) is already pulling: show their report once it lands.
        if (error.code === 'crb_in_progress') {
          setCrbPull({ status: 'pulling' })
          setTimeout(() => refresh().finally(() => setCrbPull({ status: 'idle' })), 5000)
          return
        }
        setCrbPull({ status: 'error', message: error.message })
      }
    },
    [post, refresh]
  )

  // Opening a case pulls its credit report when credit staff open it, the applicant
  // consented, and there is no report from the last CRB_FRESH_HOURS. Each pull is a
  // billable enquiry, so it runs once per visit and never repeats a fresh report.
  const autoPulledFor = useRef(null)
  useEffect(() => {
    if (state.status !== 'ready' || !may.work || autoPulledFor.current === id) return
    autoPulledFor.current = id
    const consented = allowsCreditCheck(state.consents)
    if (!state.crbProvider || !consented) return
    const latest = state.crbReports[0]
    const fresh = latest && Date.now() - new Date(latest.createdAt).getTime() < CRB_FRESH_HOURS * 3600000
    if (!fresh) pullCrb()
  }, [state, may.work, id, pullCrb])

  return { state, tab, setTab, documentId, setDocumentId, tabs, dialog, setDialog, handoff, setHandoff, figureRequest, setFigureRequest, assignees, held, readOnly, may, act, post, put, upload, crbPull, pullCrb, obligations, refresh }
}
