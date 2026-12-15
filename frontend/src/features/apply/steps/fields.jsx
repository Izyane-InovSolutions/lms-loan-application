import { LocalizationProvider } from '@mui/x-date-pickers/LocalizationProvider'
import { DatePicker } from '@mui/x-date-pickers/DatePicker'
import { AdapterDayjs } from '@mui/x-date-pickers/AdapterDayjs'
import dayjs from 'dayjs'
import { Input } from '@/shared/ui/input'
import { Select } from '@/shared/ui/select'
import { FormField } from '@/shared/form/FormField'
import { FileUploadField } from '@/shared/form/FileUploadField'
import { SummaryRow, SummarySection } from '../components/ApplicationSummary'

const datePickerSlotProps = (id) => ({
  textField: {
    id,
    fullWidth: true,
    size: 'small',
    sx: {
      '& .MuiOutlinedInput-root': {
        height: '2.75rem',
        borderRadius: 'calc(var(--radius) - 2px)',
        backgroundColor: 'hsl(var(--background))',
        fontFamily: 'inherit',
        fontSize: '1rem',
        color: 'hsl(var(--foreground))',
        '& fieldset': { borderColor: 'hsl(var(--input))' },
        '&:hover fieldset': { borderColor: 'hsl(var(--input))' },
        '&.Mui-focused fieldset': { borderColor: 'hsl(var(--ring))', borderWidth: '2px' },
      },
      '& .MuiInputBase-input': { padding: '0.5rem 0.875rem' },
    },
  },
})

/**
 * The field renderers: text, select, branch, date, birth date and upload fields, and summary rows.
 * Moved verbatim out of WizardStep (WizardSteps.jsx): ctx holds what it read there.
 */
export function makeFields(ctx) {
  const {
    analysisFor, getUploadStatus, goToStep, handleDocumentInputChange, hasCamera, setShowCameraCapture, validationErrors, confirmedFields, branches,
    branchId, onBranchChange, staffBranch, staffBranchIsTheirs,
  } = ctx

  // ---------------------------------------------------------------------------
  // Field renderers
  // ---------------------------------------------------------------------------

  const renderField = (label, value, onChange, type = 'text', placeholder = '', inputProps = {}, required = false, errorKey = '') => {
    const name = errorKey || label
    // Confirmed with a code at the start (or the ID looked up on the customer's record): not asked again.
    const confirmed = confirmedFields.has(errorKey) && String(value ?? '').trim()
    if (confirmed) inputProps = { ...inputProps, readOnly: true }
    return (
      <FormField key={label} name={name} label={label} required={required} error={validationErrors[errorKey]} hint={confirmed ? 'Confirmed when you started.' : undefined}>
        {(field) => (
          type === 'tel' ? (
            <div className="flex h-11 overflow-hidden rounded-md border border-input bg-background transition-colors focus-within:ring-2 focus-within:ring-ring focus-within:ring-offset-2 has-[input[aria-invalid=true]]:border-destructive">
              <span className="flex items-center border-r border-input bg-muted px-3.5 text-base text-muted-foreground">+260</span>
              <Input
                {...field}
                type={type}
                value={value ?? ''}
                onChange={(event) => onChange(event.target.value)}
                placeholder={placeholder}
                className="h-full rounded-none border-0 px-3.5 focus-visible:ring-0"
                {...inputProps}
              />
            </div>
          ) : (
            <Input
              {...field}
              type={type}
              value={value ?? ''}
              onChange={(event) => onChange(event.target.value)}
              placeholder={placeholder}
              {...inputProps}
            />
          )
        )}
      </FormField>
    )
  }

  const renderSelectField = (label, value, onChange, options, placeholder, required = false, errorKey = '') => {
    const name = errorKey || label
    return (
      <FormField key={label} name={name} label={label} required={required} error={validationErrors[errorKey]}>
        {(field) => (
          <Select {...field} value={value ?? ''} onChange={(event) => onChange(event.target.value)}>
            <option value="">{placeholder}</option>
            {options.map((option) => {
              const { value: optionValue, label: optionLabel } = typeof option === 'string' ? { value: option, label: option } : option
              return (
                <option key={optionValue} value={optionValue}>
                  {optionLabel}
                </option>
              )
            })}
          </Select>
        )}
      </FormField>
    )
  }

  // Optional, and left out where no branches are set up: the branch nearest the applicant.
  // No choice when the branch is already decided: staff with a branch filing for a customer
  // (their branch), or a customer finishing a draft staff started (that person's branch).
  const renderBranchField = () =>
    staffBranch ? (
      <p key="branch" className="text-sm text-muted-foreground">
        {staffBranchIsTheirs ? 'This application will go to your branch, ' : 'This application will go to our '}
        <span className="font-medium text-foreground">{staffBranch.name}</span>
        {staffBranchIsTheirs ? '.' : ' branch, where it was started.'}
      </p>
    ) : branches.length ? (
      <FormField key="branch" name="branchId" label="Your nearest branch (optional)">
        {(field) => (
          <Select {...field} value={branchId} onChange={(event) => onBranchChange(event.target.value)}>
            <option value="">No preference</option>
            {branches.map((branch) => (
              <option key={branch.id} value={branch.id}>
                {branch.town ? `${branch.name} (${branch.town})` : branch.name}
              </option>
            ))}
          </Select>
        )}
      </FormField>
    ) : null

  const renderDateField = (label, value, onChange, required = false, errorKey = '') => {
    const name = errorKey || label
    return (
      <FormField key={label} name={name} label={label} required={required} error={validationErrors[errorKey]}>
        {({ id }) => (
          <LocalizationProvider dateAdapter={AdapterDayjs}>
            <DatePicker
              value={value ? dayjs(value) : null}
              onChange={(selected) => onChange(selected ? selected.format('YYYY-MM-DD') : '')}
              slotProps={datePickerSlotProps(id)}
            />
          </LocalizationProvider>
        )}
      </FormField>
    )
  }

  const renderBirthDateField = (label, value, onChange, required = false, errorKey = '') => {
    const name = errorKey || label
    return (
      <FormField
        key={label}
        name={name}
        label={label}
        required={required}
        error={validationErrors[errorKey]}
        hint="You must be between 18 and 65."
      >
        {({ id }) => (
          <LocalizationProvider dateAdapter={AdapterDayjs}>
            <DatePicker
              value={value ? dayjs(value) : null}
              onChange={(selected) => onChange(selected ? selected.format('YYYY-MM-DD') : '')}
              minDate={dayjs().subtract(65, 'year')}
              maxDate={dayjs().subtract(18, 'year')}
              slotProps={datePickerSlotProps(id)}
            />
          </LocalizationProvider>
        )}
      </FormField>
    )
  }

  const renderUploadField = (label, field, file, required = false, acceptTypes = '.pdf', errorKey = '', cameraCapable = false, description = '') => (
    <FileUploadField
      key={field}
      name={errorKey || `documents.${field}`}
      label={label}
      description={description}
      file={file}
      accept={acceptTypes}
      required={required}
      error={validationErrors[errorKey]}
      status={getUploadStatus(field)}
      onChange={(event) => handleDocumentInputChange(field, event)}
      cameraFirst={cameraCapable && hasCamera}
      onUseCamera={() => setShowCameraCapture(true)}
      analysis={analysisFor(field)}
    />
  )

  const renderSummaryRow = (label, value) => <SummaryRow key={label} label={label} value={value} />

  const renderSummarySection = (title, rows, stepIndex) => (
    <SummarySection key={title} title={title} stepIndex={stepIndex} onEdit={goToStep}>
      {rows}
    </SummarySection>
  )

  return {
    renderField, renderSelectField, renderBranchField, renderDateField, renderBirthDateField, renderUploadField, renderSummaryRow,
    renderSummarySection,
  }
}
