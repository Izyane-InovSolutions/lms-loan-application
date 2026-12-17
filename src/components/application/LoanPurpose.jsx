/* eslint-disable react/prop-types */
import React from 'react'
import { AlertCircle, CheckCircle2, FileText, HandCoins, Landmark, Loader2, Plus, RotateCw, Trash2 } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { DateField } from '@/components/form/DateField'
import { FieldGroup } from '@/components/form/FieldGroup'
import { FileUploadField } from '@/components/form/FileUploadField'
import { FormField } from '@/components/form/FormField'
import { CLEARANCE, CONSOLIDATION, MAX_ACCOUNTS, NORMAL, kindsOf, purposeChoices, purposeIsOpen, purposeSlots, purposeType, supportingDocuments } from '@/config/loanPurposes'
import { fieldId } from '@/lib/fieldId'
import { cn } from '@/lib/utils'
import { readDocument } from '@/utils/documentSlots'

const kwacha = (value) => (value === null || value === undefined ? null : `K${Number(value).toLocaleString(undefined, { maximumFractionDigits: 2 })}`)
const today = () => new Date().toLocaleDateString('en-CA')

/**
 * "What is this loan for?" on the Loan type step: a new loan, or one that settles loans the
 * applicant already has or clears an account their credit report still shows. Shown only
 * where the workspace offers it for the loan chosen; otherwise the step is as it always was.
 *
 * Nothing here is a balance: what the applicant types about another institution's loan is
 * checked with that institution, and our own loans' figures come from our records.
 */
export function LoanPurpose({ catalog, purpose, product, documents, ownLoans, errors, getUploadStatus, actions }) {
  const type = purposeType(purpose)
  const choices = purposeChoices(catalog, product.id)
  const open = purposeIsOpen(catalog, purpose, product.id)

  if (!open && !catalog.loaded)
    return (
      <p role="status" className="flex items-center gap-2 text-sm text-muted-foreground">
        <Loader2 className="size-4 animate-spin" aria-hidden="true" />
        Loading the loans you chose to settle…
      </p>
    )
  // Chosen earlier, but not for the loan now picked (or no longer on offer): said, never dropped in silence.
  if (!open)
    return (
      <div id={fieldId('purpose.type')} tabIndex={-1} role="alert" className="flex flex-col gap-3 rounded-lg border border-warning/40 bg-warning/10 p-4 text-sm sm:flex-row sm:items-center sm:justify-between">
        <p className="text-foreground">
          {product.matching
            ? 'To settle loans you already have, choose one of the loans above: we can’t match you to one for this.'
            : `${product.name} can’t be used for what you chose earlier. Choose another loan above, or apply for a new loan only.`}
        </p>
        <Button type="button" variant="outline" size="sm" className="shrink-0" onClick={() => actions.choose(NORMAL)}>
          Apply for a new loan only
        </Button>
      </div>
    )
  if (!choices.length) return null

  return (
    <>
      <FieldGroup title="What is this loan for?" description="Choose “New loan” unless it should pay off loans you already have, or clear an account on your credit report." icon={HandCoins} columns={2}>
        <div id={fieldId('purpose.type')} tabIndex={-1} role="radiogroup" aria-label="What is this loan for?" className="grid gap-3 md:col-span-2 md:grid-cols-2">
          {choices.map((choice) => {
            const chosen = choice.key === type
            return (
              <button
                key={choice.key}
                type="button"
                role="radio"
                aria-checked={chosen}
                onClick={() => !chosen && actions.choose(choice.key)}
                className={cn(
                  'flex h-full flex-col gap-1 rounded-lg border bg-card p-4 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring',
                  chosen ? 'border-primary ring-1 ring-primary' : 'hover:bg-muted/40'
                )}
              >
                <span className="flex items-start justify-between gap-2">
                  <span className="font-semibold text-foreground">{choice.label}</span>
                  {chosen ? <CheckCircle2 className="size-5 shrink-0 text-primary" aria-hidden="true" /> : null}
                </span>
                <span className="text-sm text-muted-foreground">{choice.description}</span>
              </button>
            )
          })}
        </div>
      </FieldGroup>
      {type === NORMAL ? null : type === CLEARANCE ? (
        <ReportedAccounts catalog={catalog} purpose={purpose} documents={documents} errors={errors} getUploadStatus={getUploadStatus} actions={actions} />
      ) : (
        <LoansToSettle catalog={catalog} purpose={purpose} documents={documents} ownLoans={ownLoans} errors={errors} getUploadStatus={getUploadStatus} actions={actions} />
      )}
    </>
  )
}

function ListError({ name, message }) {
  return (
    <div id={fieldId(name)} tabIndex={-1} className="md:col-span-2">
      {message ? (
        <p role="alert" className="flex items-start gap-1.5 text-sm font-medium text-destructive">
          <AlertCircle className="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
          {message}
        </p>
      ) : null}
    </div>
  )
}

function LoansToSettle({ catalog, purpose, documents, ownLoans, errors, getUploadStatus, actions }) {
  const kinds = kindsOf(catalog, purpose.type)
  const other = kinds.find((kind) => kind !== 'internal')
  const loans = purpose.loans || []
  const elsewhere = loans.map((loan, index) => ({ loan, index })).filter(({ loan }) => loan.kind !== 'internal')
  const full = loans.length >= catalog.maximumLoans
  const shared = { catalog, purpose, documents, errors, getUploadStatus, actions, ownLoans: ownLoans.loans }

  return (
    <>
      <ListError name="purpose.loans" message={errors['purpose.loans']} />
      {purpose.type === CONSOLIDATION ? (
        <p className="text-sm text-muted-foreground">
          Choose or add at least {catalog.minimumConsolidation} loans to combine into this one, and up to {catalog.maximumLoans}.
        </p>
      ) : null}
      {kinds.includes('internal') ? (
        <FieldGroup title="Your loans with us" description="Choose the ones this loan should pay off. We take what you owe from our own records on the day we settle it." icon={Landmark} columns={1}>
          <OwnLoans {...shared} state={ownLoans} full={full} />
        </FieldGroup>
      ) : null}
      {other
        ? elsewhere.map(({ loan, index }, position) => (
            <CreditorLoan key={index} {...shared} loan={loan} index={index} title={`${other === 'non_performing' ? 'Account to settle' : 'Loan at another institution'}${elsewhere.length > 1 ? ` ${position + 1}` : ''}`} removable={kinds.length > 1 || elsewhere.length > 1} />
          ))
        : null}
      {other ? (
        <div>
          <Button type="button" variant="outline" size="sm" disabled={full} onClick={() => actions.addLoan(other)}>
            <Plus />
            {elsewhere.length ? 'Add another' : 'Add a loan at another institution'}
          </Button>
          {full ? <p className="mt-2 text-xs text-muted-foreground">One application can settle up to {catalog.maximumLoans} loans.</p> : null}
        </div>
      ) : null}
    </>
  )
}

/** The applicant's own loans, as our records have them, to tick. Nobody else's are ever listed. */
function OwnLoans({ catalog, purpose, documents, errors, getUploadStatus, actions, state, full }) {
  if (state.status === 'error')
    return (
      <div role="alert" className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-warning/40 bg-warning/10 p-3 text-sm">
        <span>{state.message}</span>
        <Button type="button" variant="outline" size="sm" onClick={state.retry}>
          <RotateCw />
          Try again
        </Button>
      </div>
    )
  if (state.status !== 'ready' && !state.loans.length)
    return (
      <p role="status" className="flex items-center gap-2 text-sm text-muted-foreground">
        <Loader2 className="size-4 animate-spin" aria-hidden="true" />
        Looking for your loans…
      </p>
    )
  // Chosen before and no longer found (paid off since, or another ID entered): still listed, to take off.
  const gone = (purpose.loans || []).filter((loan) => loan.kind === 'internal' && state.status === 'ready' && !state.loans.some((own) => own.id === loan.loanId))
  if (!state.loans.length && !gone.length) return <p className="text-sm text-muted-foreground">We found no loans with us that you’re still repaying, for the contact and ID on this application.</p>

  return (
    <ul className="grid gap-3">
      {gone.map((loan) => (
        <li key={loan.loanId} className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-warning/40 bg-warning/10 p-4 text-sm">
          <span>A loan you chose earlier is no longer one we can settle here.</span>
          <Button type="button" variant="outline" size="sm" onClick={() => actions.toggleOwn(loan.loanId)}>
            Take it off
          </Button>
        </li>
      ))}
      {state.loans.map((own) => {
        const index = (purpose.loans || []).findIndex((loan) => loan.kind === 'internal' && loan.loanId === own.id)
        const chosen = index >= 0
        const disabled = !chosen && (!own.available || full)
        return (
          <li key={own.id} className={cn('rounded-lg border bg-card p-4', chosen && 'border-primary ring-1 ring-primary', disabled && 'opacity-70')}>
            <label className={cn('flex items-start gap-3', disabled ? 'cursor-not-allowed' : 'cursor-pointer')}>
              <input type="checkbox" className="mt-1 size-4 accent-primary" checked={chosen} disabled={disabled} onChange={() => actions.toggleOwn(own.id)} />
              <span className="min-w-0 flex-1">
                <span className="block font-semibold text-foreground">
                  {own.productName} {own.reference}
                </span>
                <span className="block text-sm text-muted-foreground">
                  {[own.originalAmount !== null ? `${kwacha(own.originalAmount)} borrowed` : null, own.tenure ? `over ${own.tenure} months` : null, own.monthlyRepayment !== null ? `${kwacha(own.monthlyRepayment)} a month` : null].filter(Boolean).join(' · ')}
                </span>
                <span className="mt-1 block text-sm text-foreground">
                  {own.settlementAmount !== null && own.settlementAmount !== undefined ? (
                    <>
                      Settlement today: <span className="font-semibold">{kwacha(own.settlementAmount)}</span>
                    </>
                  ) : (
                    'An officer will confirm what is left to pay.'
                  )}
                </span>
                {own.unavailableReason ? <span className="mt-1 block text-sm text-warning">{own.unavailableReason}</span> : null}
              </span>
            </label>
            {chosen ? <Papers catalog={catalog} purpose={purpose} documents={documents} errors={errors} getUploadStatus={getUploadStatus} actions={actions} index={index} /> : null}
          </li>
        )
      })}
    </ul>
  )
}

/** The files one loan or account needs: its quotation or letter, and whatever the purpose also asks for. */
function Papers({ catalog, purpose, documents, errors, getUploadStatus, actions, index, ownLoans = [], describe = () => '' }) {
  const slots = purposeSlots(catalog, purpose, ownLoans).filter((entry) => entry.index === index)
  if (!slots.length) return null
  return (
    <div className="mt-4 grid gap-5 md:col-span-full md:grid-cols-2">
      {slots.map(({ slot, name, kind }) => (
        <FileUploadField
          key={slot}
          name={`documents.${slot}`}
          label={name}
          required
          description={describe(kind)}
          file={readDocument(documents, slot)}
          accept="application/pdf,image/jpeg,image/png"
          error={errors[`documents.${slot}`]}
          status={getUploadStatus(slot)}
          onChange={(event) => actions.file(slot, event)}
        />
      ))}
    </div>
  )
}

function Field({ at, field, label, value, error, onChange, required = false, hint, type = 'text', inputMode, placeholder, maxLength }) {
  return (
    <FormField name={`${at}.${field}`} label={label} required={required} error={error} hint={hint}>
      {(control) => <Input {...control} type={type} inputMode={inputMode} value={value} placeholder={placeholder} maxLength={maxLength} onChange={(event) => onChange(field, event.target.value)} />}
    </FormField>
  )
}

const digits = (value) => value.replace(/[^0-9]/g, '')
const decimals = (value) => value.replace(/[^0-9.]/g, '')

function Heading({ icon: Icon, children, onRemove, removeLabel }) {
  return (
    <div className="flex items-center justify-between gap-3 border-b pb-3">
      <h3 className="flex items-center gap-2 font-semibold text-foreground">
        <Icon className="size-4 text-primary" aria-hidden="true" />
        {children}
      </h3>
      {onRemove ? (
        <Button type="button" variant="ghost" size="sm" onClick={onRemove} aria-label={removeLabel}>
          <Trash2 />
          Remove
        </Button>
      ) : null}
    </div>
  )
}

/** A loan somewhere else: what the applicant knows about it, and the creditor's own quotation. */
function CreditorLoan({ catalog, purpose, documents, errors, getUploadStatus, actions, ownLoans, loan, index, title, removable }) {
  const at = `purpose.loans.${index}`
  const set = (field, value) => actions.updateLoan(index, field, value)
  const props = (field) => ({ at, field, value: loan[field] ?? '', error: errors[`${at}.${field}`], onChange: set })
  const amount = (field) => ({ ...props(field), inputMode: 'decimal', onChange: (key, value) => set(key, decimals(value)) })
  return (
    <section aria-label={title} className="rounded-lg border bg-card p-5 shadow-soft sm:p-6">
      <Heading icon={Landmark} onRemove={removable ? () => actions.removeLoan(index) : null} removeLabel={`Remove ${title.toLowerCase()}`}>
        {title}
      </Heading>
      <div className="mt-5 grid gap-5 md:grid-cols-2 xl:grid-cols-3">
        <Field {...props('institution')} label="Institution" required placeholder="e.g. the bank’s full name" maxLength={160} />
        <Field {...props('accountReference')} label="Loan or account number" required hint="As it is written on the quotation." maxLength={80} />
        <Field {...amount('originalAmount')} label="Amount you first borrowed (K)" required />
        <Field {...amount('outstandingBalance')} label="What you still owe (K)" required />
        <Field {...amount('monthlyRepayment')} label="Monthly repayment (K)" required />
        <Field {...props('remainingTenure')} label="Months left" required inputMode="numeric" onChange={(key, value) => set(key, digits(value).slice(0, 3))} />
      </div>
      <div className="mt-6 grid gap-5 border-t pt-5 md:grid-cols-2 xl:grid-cols-3">
        <Field {...amount('settlementAmount')} label="Settlement amount (K)" required hint="What the institution quotes to close the loan. It can differ from what you owe." />
        <DateField name={`${at}.quotationIssuedOn`} label="Date on the quotation" required max={today()} value={loan.quotationIssuedOn} error={errors[`${at}.quotationIssuedOn`]} onChange={(value) => set('quotationIssuedOn', value)} />
        <DateField name={`${at}.quotationExpiresOn`} label="Quotation valid until" value={loan.quotationExpiresOn} error={errors[`${at}.quotationExpiresOn`]} hint="Leave blank if it doesn’t say." onChange={(value) => set('quotationExpiresOn', value)} />
      </div>
      <Papers
        catalog={catalog}
        purpose={purpose}
        documents={documents}
        errors={errors}
        getUploadStatus={getUploadStatus}
        actions={actions}
        ownLoans={ownLoans}
        index={index}
        describe={(kind) => (kind === 'quotation' ? 'The letter or statement from the institution that says how much closes the loan.' : '')}
      />
      <div className="mt-6 border-t pt-5">
        <p className="text-sm font-medium text-foreground">Who can we ask about this loan?</p>
        <p className="mt-1 text-sm text-muted-foreground">We check the settlement amount with the institution before anything is approved. Give a phone number or an email address.</p>
        <div className="mt-4 grid gap-5 md:grid-cols-2 xl:grid-cols-3">
          <Field {...props('contactName')} label="Contact person or department" maxLength={120} />
          <Field {...props('contactPhone')} label="Their phone number" type="tel" maxLength={40} />
          <Field {...props('contactEmail')} label="Their email address" type="email" maxLength={200} />
        </div>
      </div>
    </section>
  )
}

/** Accounts the applicant has settled but their credit report still shows, each with its clearance letter if they have one. */
function ReportedAccounts({ catalog, purpose, documents, errors, getUploadStatus, actions }) {
  const accounts = purpose.accounts || []
  const letters = catalog.clearanceLetters
  const limit = letters ? (letters.maximumFileKb >= 1024 ? `${Math.round((letters.maximumFileKb / 1024) * 10) / 10} MB` : `${letters.maximumFileKb} KB`) : ''
  const shared = { catalog, purpose, documents, errors, getUploadStatus, actions }
  const asksForMore = supportingDocuments(catalog, purpose.type).length > 0
  return (
    <>
      <p className="rounded-md bg-accent/60 px-4 py-3 text-sm text-accent-foreground">
        A clearance letter doesn’t approve the loan. We confirm it with the institution that issued it, and your application then goes through our usual checks. A letter on its own doesn’t change your credit report.
      </p>
      <ListError name="purpose.accounts" message={errors['purpose.accounts']} />
      {accounts.map((account, index) => {
        const at = `purpose.accounts.${index}`
        const set = (field, value) => actions.updateAccount(index, field, value)
        const props = (field) => ({ at, field, value: account[field] ?? '', error: errors[`${at}.${field}`], onChange: set })
        const title = `Reported account${accounts.length > 1 ? ` ${index + 1}` : ''}`
        return (
          <section key={index} aria-label={title} className="rounded-lg border bg-card p-5 shadow-soft sm:p-6">
            <Heading icon={FileText} onRemove={accounts.length > 1 ? () => actions.removeAccount(index) : null} removeLabel={`Remove ${title.toLowerCase()}`}>
              {title}
            </Heading>
            <div className="mt-5 grid gap-5 md:grid-cols-2 xl:grid-cols-3">
              <Field {...props('institution')} label="Institution" required maxLength={160} />
              <Field {...props('accountReference')} label="Loan or account number" required maxLength={80} />
              <Field {...props('balance')} label="Balance your report shows (K)" inputMode="decimal" onChange={(key, value) => set(key, decimals(value))} />
              <Field {...props('classification')} label="How it is reported" placeholder="e.g. Written off, In arrears" maxLength={80} />
              <DateField name={`${at}.classifiedOn`} label="Reported since" max={today()} value={account.classifiedOn} error={errors[`${at}.classifiedOn`]} onChange={(value) => set('classifiedOn', value)} />
            </div>
            <fieldset id={fieldId(`${at}.hasLetter`)} tabIndex={-1} className="mt-6 border-t pt-5">
              <legend className="float-left w-full text-sm font-medium text-foreground">
                Do you have a clearance letter for this account? <span className="text-destructive" aria-hidden="true">*</span>
              </legend>
              <div className="clear-both flex flex-wrap gap-5 pt-3 text-sm">
                {[
                  ['yes', 'Yes, I can upload it'],
                  ['no', 'Not yet'],
                ].map(([value, label]) => (
                  <label key={value} className="flex items-center gap-2">
                    <input type="radio" name={`${at}.hasLetter`} value={value} checked={account.hasLetter === value} onChange={() => set('hasLetter', value)} className="size-4 accent-primary" />
                    {label}
                  </label>
                ))}
              </div>
              {errors[`${at}.hasLetter`] ? (
                <p role="alert" className="mt-2 text-sm font-medium text-destructive">
                  {errors[`${at}.hasLetter`]}
                </p>
              ) : null}
              {account.hasLetter === 'no' ? <p className="mt-2 text-sm text-muted-foreground">You can apply now and upload it later from “My applications”. We may not be able to decide without it.</p> : null}
            </fieldset>
            {account.hasLetter === 'yes' ? (
              <div className="mt-5 grid gap-5 md:grid-cols-2 xl:grid-cols-3">
                <Field {...props('letterReference')} label="Letter’s reference number" required hint="Enter “none” if it has none." maxLength={120} />
                <Field {...props('letterIssuer')} label="Who issued it" hint="Leave blank if it is the institution above." maxLength={160} />
                <DateField name={`${at}.letterIssuedOn`} label="Date on the letter" required max={today()} value={account.letterIssuedOn} error={errors[`${at}.letterIssuedOn`]} onChange={(value) => set('letterIssuedOn', value)} />
                <DateField name={`${at}.letterClearedOn`} label="Date the account was cleared" required max={today()} value={account.letterClearedOn} error={errors[`${at}.letterClearedOn`]} onChange={(value) => set('letterClearedOn', value)} />
              </div>
            ) : null}
            {account.hasLetter === 'yes' || asksForMore ? <Papers {...shared} index={index} describe={(kind) => (kind === 'letter' && limit ? `Up to ${limit}.` : '')} /> : null}
          </section>
        )
      })}
      <div>
        <Button type="button" variant="outline" size="sm" disabled={accounts.length >= MAX_ACCOUNTS} onClick={actions.addAccount}>
          <Plus />
          Add another account
        </Button>
      </div>
    </>
  )
}
