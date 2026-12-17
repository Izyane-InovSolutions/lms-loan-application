/* eslint-disable react/prop-types */
import React from 'react'
import { LocalizationProvider } from '@mui/x-date-pickers/LocalizationProvider'
import { DatePicker } from '@mui/x-date-pickers/DatePicker'
import { AdapterDayjs } from '@mui/x-date-pickers/AdapterDayjs'
import dayjs from 'dayjs'

import { FormField } from './FormField'

/** Shared MUI DatePicker styling, mapped onto our design tokens. */
export const datePickerSlotProps = (id) => ({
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

/** A labelled date, held as YYYY-MM-DD ('' when there is none). `min` and `max` are dates of the same form. */
export function DateField({ name, label, value, onChange, required = false, error, hint, min, max, className }) {
  return (
    <FormField name={name} label={label} required={required} error={error} hint={hint} className={className}>
      {({ id }) => (
        <LocalizationProvider dateAdapter={AdapterDayjs}>
          <DatePicker
            value={value ? dayjs(value) : null}
            onChange={(selected) => onChange(selected?.isValid() ? selected.format('YYYY-MM-DD') : '')}
            minDate={min ? dayjs(min) : undefined}
            maxDate={max ? dayjs(max) : undefined}
            slotProps={datePickerSlotProps(id)}
          />
        </LocalizationProvider>
      )}
    </FormField>
  )
}
