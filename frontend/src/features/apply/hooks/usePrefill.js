import { useEffect, useState } from 'react'
import { useLastLoan } from '../api/queries'
import { isAssistedFlagSet } from '@/shared/lib/assisted'
import { fillEmptySections, fillForm } from '@/domain/kyc'

/**
 * "Confirm it's you", and filling the form from the customer's record or their last loan.
 * Split out of pages/ApplyPage.jsx with its statements unchanged.
 */
export function usePrefill(flow, form) {
  const { selectedLoanType } = flow
  const {
    personalData, setPersonalData, businessData, setBusinessData, customerOptions, assistedBy, localDraftSummary, syncConflictMessage, draftToken,
    needsVerification, confirmContact,
  } = form

  // "Confirm it's you" (VerifyContactDialog): open with what to do once confirmed.
  const [verifyDialog, setVerifyDialog] = useState(null)
  const contactDetails =
    selectedLoanType === 'personal'
      ? { email: personalData.personalInfo.email, phone: personalData.personalInfo.phone }
      : { email: businessData.directorInfo.applicantEmail, phone: businessData.directorInfo.applicantPhone }
  const onContactVerified = async (ticket) => {
    const token = await confirmContact(ticket)
    if (!token) throw new Error(syncConflictMessage() || 'We couldn’t save your application to our server. Check your connection and try again.')
    const after = verifyDialog?.after
    setVerifyDialog(null)
    after?.()
  }

  // Nothing is asked until the applicant confirms it's them; not for an agent's customer, nor
  // while the "resume or start fresh" choice for this device's copy is open.
  const confirmFirst = needsVerification && !assistedBy && !isAssistedFlagSet() && !localDraftSummary
  // The start screen (ConfirmItsYou): confirmed details go into the form first, then the
  // draft is saved with the ticket once the form holds them (the save reads the form).
  const [startTicket, setStartTicket] = useState(null)
  const [startError, setStartError] = useState('')
  // `fill`: the customer's record (Settings → Customer records), once they confirmed a code.
  const onStartVerified = ({ ticket, email, phone, channel, value, fill }) => {
    setStartError('')
    const confirmedPhone = channel === 'phone' ? value : phone
    const phoneValue = String(confirmedPhone || '').replace(/\D/g, '').slice(-9)
    const filled = (data) => (fill ? fillForm(data, fill.values, { idField: fill.idField, id: fill.id }) : data)
    if (selectedLoanType === 'personal') {
      setPersonalData((prev) => {
        const next = filled(prev)
        return { ...next, personalInfo: { ...next.personalInfo, email, ...(phoneValue ? { phone: phoneValue } : {}) } }
      })
    } else {
      setBusinessData((prev) => {
        const next = filled(prev)
        return { ...next, directorInfo: { ...next.directorInfo, applicantEmail: email, ...(phoneValue ? { applicantPhone: phoneValue } : {}) } }
      })
    }
    const fromRecord = Boolean(fill && Object.keys(fill.values || {}).length)
    if (fromRecord) setFilledFromRecord(true)
    // An NRC is a Zambian's: the form then asks for it, not a passport.
    if (fill?.idField === 'personalInfo.nrc') {
      setPersonalData((prev) => (prev.employmentInfo.nationality ? prev : { ...prev, employmentInfo: { ...prev.employmentInfo, nationality: 'Zambia' } }))
    }
    // What was confirmed at the start isn't asked again: shown on the form, locked.
    const form = selectedLoanType === 'personal' ? 'personal' : 'business'
    const confirmed = new Set()
    if (channel !== 'phone') confirmed.add(form === 'personal' ? 'personalInfo.email' : 'directorInfo.applicantEmail')
    if (channel === 'phone') confirmed.add(form === 'personal' ? 'personalInfo.phone' : 'directorInfo.applicantPhone')
    if (fromRecord && fill.idField) confirmed.add(fill.idField)
    setConfirmedFields(confirmed)
    setStartTicket({ ticket, email: email.toLowerCase() })
    // No record from the institution: offer their last loan, once the draft is saved as theirs.
    if (!fromRecord) setLookForLastLoan(true)
  }
  // Their last loan with us, offered once they've confirmed it's them (Settings → Credit
  // workflow → Applicant experience): the server answers only for the confirmed draft.
  const [lookForLastLoan, setLookForLastLoan] = useState(false)
  const [lastLoanRequest, setLastLoanRequest] = useState(null)
  const [lastLoan, setLastLoan] = useState(null)
  useEffect(() => {
    if (!lookForLastLoan || !draftToken || !customerOptions.prefillFromLastLoan) return
    setLookForLastLoan(false)
    setLastLoanRequest({ token: draftToken, type: selectedLoanType })
  }, [lookForLastLoan, draftToken, customerOptions.prefillFromLastLoan, selectedLoanType])
  // Offered once, when the answer arrives; dismissing or using it clears the offer. A failure says nothing.
  const { data: lastLoanAnswer } = useLastLoan(lastLoanRequest)
  useEffect(() => {
    if (lastLoanAnswer?.formState) setLastLoan(lastLoanAnswer)
  }, [lastLoanAnswer])
  const fillFromLastLoan = () => {
    const source = selectedLoanType === 'personal' ? lastLoan.formState.personalData : lastLoan.formState.businessData
    const apply = (data) => fillEmptySections(data, source)
    if (selectedLoanType === 'personal') setPersonalData(apply)
    else setBusinessData(apply)
    setPrefilledFromPrevious(true)
    setLastLoan(null)
  }
  const [filledFromRecord, setFilledFromRecord] = useState(false)
  const [prefilledFromPrevious, setPrefilledFromPrevious] = useState(false)
  const [confirmedFields, setConfirmedFields] = useState(() => new Set())
  useEffect(() => {
    if (!startTicket || String(contactDetails.email || '').trim().toLowerCase() !== startTicket.email) return
    let live = true
    confirmContact(startTicket.ticket).then((token) => {
      if (!live) return
      if (!token) setStartError(syncConflictMessage() || 'We couldn’t start your application. Check your connection and try again.')
      setStartTicket(null)
    })
    return () => {
      live = false
    }
  }, [startTicket, contactDetails.email, confirmContact, syncConflictMessage])

  return {
    verifyDialog, setVerifyDialog, contactDetails, onContactVerified, confirmFirst, startTicket, startError, onStartVerified, lastLoan, setLastLoan,
    fillFromLastLoan, filledFromRecord, prefilledFromPrevious, confirmedFields,
  }
}
