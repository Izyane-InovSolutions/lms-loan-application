import { useCatalogQuery } from '../api/catalog'
import { DEFAULT_LOAN_TYPES, LOAN_PRODUCTS } from '../../domain/loanProducts'
import { DEFAULT_COLLATERAL_CATALOG, activeCatalog } from '../../domain/collateral'

/*
 * Loan products as configured in the workspace (Settings → Loan products), and the
 * collateral applicants can pledge (active types and items, src/domain/collateral.js).
 *
 * Starts from the built-in defaults so the page renders at once, then swaps in the
 * configured values. Fetched once per page load and shared by every component.
 */

const DEFAULT_CATALOG = {
  products: LOAN_PRODUCTS,
  loanTypes: DEFAULT_LOAN_TYPES,
  collateralCatalog: activeCatalog(DEFAULT_COLLATERAL_CATALOG),
  // The credit bureau check (Settings → Credit bureau): null until the workspace answers.
  creditCheck: null,
  // Whether applicants confirm their email or phone with a code as they start: null until the workspace answers.
  applicantVerification: null,
  // Which customer lookups the start screen offers (Settings → Customer records): null when off.
  kyc: null,
  // The branches an applicant can name as nearest (Branches page): active ones only.
  branches: [],
  // Whether an agent's customer confirms with an emailed code (Settings → Applicant experience).
  assistedConsentCode: true,
  loaded: false,
}

// The workspace's answer, filled in where it leaves something out.
const toCatalog = ({ products, loanTypes, collateralCatalog, creditCheck, applicantVerification, kyc, branches, assistedConsentCode }) => ({
  products,
  loanTypes: loanTypes || DEFAULT_CATALOG.loanTypes,
  collateralCatalog: collateralCatalog || DEFAULT_CATALOG.collateralCatalog,
  creditCheck: creditCheck || null,
  applicantVerification: applicantVerification || null,
  kyc: kyc || null,
  branches: branches || [],
  assistedConsentCode: assistedConsentCode !== false,
  loaded: true,
})

// Keep the defaults, but say loading is over, so a page waiting on an added product stops waiting.
const FAILED = { ...DEFAULT_CATALOG, loaded: true }

/** { products, loanTypes, collateralCatalog, creditCheck, applicantVerification, loaded }: `loaded` turns true once the workspace's own answer (or a failure) is in. */
export function useProductCatalog() {
  const { data, isError, isFetching } = useCatalogQuery(toCatalog)
  // Asked again after a failure (a screen mounting), it is loading again until the answer.
  return data || (isError && !isFetching ? FAILED : DEFAULT_CATALOG)
}

/** The products applicants can apply for. */
export function useProducts() {
  return useProductCatalog().products
}

/** The collateral applicants can pledge: { types, items }. */
export function useCollateralCatalog() {
  return useProductCatalog().collateralCatalog
}

/** One product by id, falling back to the built-in definition if it is switched off or unknown. */
export function useProduct(id) {
  const products = useProducts()
  return products.find((product) => product.id === id) || LOAN_PRODUCTS.find((product) => product.id === id)
}
