import * as React from 'react'

import { useUppercaseFields } from '@/shared/form/UppercaseFields'
import { UPPERCASE } from '@/shared/lib/upperCaseInput'
import { cn } from '@/shared/lib/utils'

// Inside the application form (UppercaseFields), email fields are rendered as text fields so the
// capitals handler (shared/lib/upperCaseInput) can keep the caret in place: browsers give no caret
// position on type="email". inputMode keeps the email keyboard, and pattern keeps a basic native
// check for forms that use one.
const EMAIL_PATTERN = '[^@\\s]+@[^@\\s]+\\.[^@\\s]+'
const uppercaseProps = (type, props) => ({
  [UPPERCASE]: '',
  ...(type === 'email' ? { type: 'text', inputMode: 'email', spellCheck: false, pattern: EMAIL_PATTERN } : { type }),
  ...props,
})

const Input = React.forwardRef(({ className, type, ...props }, ref) => {
  const uppercase = useUppercaseFields()
  return (
    <input
      {...(uppercase ? uppercaseProps(type, props) : { type, ...props })}
      ref={ref}
      className={cn(
        'flex h-11 w-full rounded-md border border-input bg-background px-3.5 py-2 text-base ring-offset-background transition-colors',
        'placeholder:text-muted-foreground/70',
        'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2',
        'disabled:cursor-not-allowed disabled:opacity-50',
        'aria-[invalid=true]:border-destructive aria-[invalid=true]:focus-visible:ring-destructive',
        className
      )}
    />
  )
})
Input.displayName = 'Input'

export { Input }
