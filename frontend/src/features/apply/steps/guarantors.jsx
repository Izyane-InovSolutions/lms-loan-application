import { Plus, Trash2, Users } from 'lucide-react'
import { GUARANTOR_REQUIREMENTS, MAX_GUARANTORS, RELATIONSHIPS } from '@/domain/guarantors'
import { Button } from '@/shared/ui/button'
import { Input } from '@/shared/ui/input'
import { Select } from '@/shared/ui/select'
import { Badge } from '@/shared/ui/badge'
import { FormField } from '@/shared/form/FormField'

/**
 * Guarantors on the Loan terms step.
 * Moved verbatim out of WizardStep (WizardSteps.jsx): ctx holds what it read there.
 */
export function makeGuarantors(ctx) {
  const { addGuarantor, updateGuarantor, removeGuarantor, product, validationErrors, activeData } = ctx

  /** The guarantors the product asks for: a row each (name, NRC, phone, relationship, address), up to MAX_GUARANTORS. */
  const renderGuarantors = () => {
    const people = activeData.guarantors || []
    const required = product.guarantors?.requirement === 'required'
    const field = (index, key, label, props = {}) => (
      <FormField name={`guarantors.${index}.${key}`} label={label} required={key !== 'email'} error={validationErrors[`guarantors.${index}.${key}`]} hint={props.hint}>
        {(input) => <Input {...input} type={props.type} value={people[index]?.[key] || ''} placeholder={props.placeholder} inputMode={props.inputMode} onChange={(event) => updateGuarantor(index, key, event.target.value)} />}
      </FormField>
    )
    return (
      <fieldset className="rounded-lg border bg-card p-5 shadow-soft sm:p-6">
        <legend className="sr-only">Guarantors</legend>
        <div className="flex flex-wrap items-start justify-between gap-3 border-b border-border pb-4">
          <div className="flex items-start gap-3">
            <span className="grid size-9 shrink-0 place-items-center rounded-md bg-accent text-accent-foreground">
              <Users className="size-4" aria-hidden="true" />
            </span>
            <div>
              <h2 className="flex items-baseline gap-2 text-base font-semibold tracking-tight">
                Guarantors
                <span className={required ? 'text-xs font-medium text-destructive' : 'text-xs font-normal text-muted-foreground'}>{GUARANTOR_REQUIREMENTS[product.guarantors.requirement].label.toLowerCase()}</span>
              </h2>
              <p className="mt-1 text-sm text-muted-foreground">Someone who agrees to repay the loan if you can’t. We may contact them before we decide.</p>
            </div>
          </div>
          {people.length < MAX_GUARANTORS ? (
            <Button type="button" variant="outline" size="sm" onClick={addGuarantor}>
              <Plus />
              {people.length ? 'Add another guarantor' : 'Add a guarantor'}
            </Button>
          ) : null}
        </div>
        {validationErrors.guarantors ? (
          <p id="field-guarantors" tabIndex={-1} role="alert" className="mt-4 text-sm font-medium text-destructive">
            {validationErrors.guarantors}
          </p>
        ) : null}
        <div className="mt-5 space-y-4">
          {people.length ? (
            people.map((_, index) => (
              <div key={index} className="rounded-md border border-border bg-secondary/40 p-4">
                <div className="mb-4 flex items-center justify-between gap-3">
                  <Badge variant="secondary">Guarantor {index + 1}</Badge>
                  <Button type="button" variant="ghost" size="sm" onClick={() => removeGuarantor(index)} className="h-8 text-destructive hover:bg-destructive/10 hover:text-destructive">
                    <Trash2 />
                    Remove
                  </Button>
                </div>
                <div className="grid gap-5 md:grid-cols-2">
                  {field(index, 'name', 'Full name')}
                  {field(index, 'nrc', 'NRC', { placeholder: '123456/78/9' })}
                  {field(index, 'phone', 'Phone', { placeholder: '971234567', inputMode: 'numeric' })}
                  {field(index, 'email', 'Email (optional)', { type: 'email' })}
                  <FormField name={`guarantors.${index}.relationship`} label="How they know you" required error={validationErrors[`guarantors.${index}.relationship`]}>
                    {(input) => (
                      <Select {...input} value={people[index]?.relationship || ''} onChange={(event) => updateGuarantor(index, 'relationship', event.target.value)}>
                        <option value="">Choose…</option>
                        {RELATIONSHIPS.map((relationship) => (
                          <option key={relationship} value={relationship}>
                            {relationship}
                          </option>
                        ))}
                      </Select>
                    )}
                  </FormField>
                  {field(index, 'address', 'Where they live')}
                </div>
              </div>
            ))
          ) : (
            <p className="text-sm text-muted-foreground">{required ? 'Add at least one guarantor.' : 'No guarantor added.'}</p>
          )}
        </div>
      </fieldset>
    )
  }

  return { renderGuarantors }
}
