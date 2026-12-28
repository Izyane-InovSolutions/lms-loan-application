import { createContext, useContext } from 'react'

/**
 * Marks the loan application form, the only place where what is typed is turned into capitals.
 *
 * Every <Input> rendered inside is tagged data-uppercase, which the document-level handler in
 * shared/lib/upperCaseInput acts on. A React context, not a wrapping DOM attribute, so fields in
 * dialogs the form opens (they render in a portal, outside its DOM tree) are covered too.
 */
const UppercaseContext = createContext(false)

export function UppercaseFields({ children }) {
  return <UppercaseContext.Provider value={true}>{children}</UppercaseContext.Provider>
}

export const useUppercaseFields = () => useContext(UppercaseContext)
