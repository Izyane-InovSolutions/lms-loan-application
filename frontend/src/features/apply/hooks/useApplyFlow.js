import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useLocation, useNavigate, useParams } from 'react-router-dom'
import { useProductCatalog } from '@/shared/hooks/useProducts'
import { getProduct, matchingProduct } from '@/domain/loanProducts'
import { asksForCollateral } from '@/domain/collateral'
import { STEP_TITLES, applyPath, isLoanType, isProductSlug, isValidStepSlug, stepIndex, stepIndexOf, stepSlug } from '@/domain/applicationSteps'
import { CRB_ENABLED } from '../formDefaults'

/**
 * The loan product and the step, which the URL owns, and moving between steps. Split out of
 * pages/ApplyPage.jsx with its statements unchanged.
 */
export function useApplyFlow() {
  const location = useLocation()
  // A loan picked on the landing page: the Loan type step shows it to confirm, with the
  // others a click away. Kept from the first visit, since moving between steps drops router state.
  const [confirmChosenProduct, setConfirmChosenProduct] = useState(() => Boolean(location.state?.productChosen))
  const navigate = useNavigate()
  const { type: typeParam, step: stepParam } = useParams()

  // The URL owns which loan product and which step we are on. Everything else stays
  // component state, so a refresh or a Back press lands on the right screen while
  // the draft layer restores the answers. The product's form (personal or business)
  // decides the steps, the questions and the checks; the product its name, pricing,
  // documents and collateral.
  const { products: offered, loanTypes, collateralCatalog, creditCheck, applicantVerification, kyc: kycLookups, branches, assistedConsentCode, loaded: productsLoaded } = useProductCatalog()
  // The branch the applicant says is nearest: optional, and only offered where branches are set up.
  const [branchId, setBranchId] = useState('')
  // The credit bureau check: the workspace's answer once loaded, else the build's setting.
  const crbSetting = { enabled: creditCheck ? creditCheck.bureau : CRB_ENABLED, askConsent: creditCheck ? creditCheck.askConsent : true }
  // The products on offer, and each loan type's "we'll match you" application (match-<type>, loanProducts.js).
  const products = useMemo(() => [...offered, ...loanTypes.map((type) => matchingProduct(type, offered)).filter(Boolean)], [offered, loanTypes])
  const routeProduct = products.find((entry) => entry.id === typeParam)
  const fallbackForm = typeParam === 'business' || location.state?.type === 'business' ? 'business' : 'personal'
  const product =
    routeProduct ||
    products.find((entry) => entry.id === fallbackForm) ||
    products.find((entry) => entry.form === fallbackForm) ||
    products[0] ||
    getProduct(fallbackForm)
  // An added product is only known once the workspace's products have loaded; until
  // then its URL is left alone rather than "corrected" to a built-in product.
  const awaitingProduct = !routeProduct && !productsLoaded && isProductSlug(typeParam) && !isLoanType(typeParam)
  // "We'll match you": before a product is chosen the application is the loan type's matching one;
  // once chosen it is that product's, still remembering it was matched (loanData.matchType).
  const choosingProduct = Boolean(product.matching)
  const selectedProductId = product.id
  const selectedLoanType = product.form
  // Collateral is pledged on the loan terms step, so its name says so when the product asks for it.
  const stepTitles = STEP_TITLES[selectedLoanType].map((title) =>
    title === 'Loan Terms' && asksForCollateral(product) ? 'Loan & Collateral' : title
  )
  const currentStep = stepIndex(selectedLoanType, stepParam)
  // The step by name ('loan-type', 'documents', 'loan-terms', …), so nothing depends on its position.
  const step = stepSlug(selectedLoanType, currentStep)
  const stepAt = useCallback((slug) => stepIndexOf(selectedLoanType, slug), [selectedLoanType])
  // The first two steps are the applicant's own details (personal or business form).
  const onApplicantStep = step === 'personal-information' || step === 'business-information'

  // Mirrors of the derived values, updated eagerly by the setters below so that
  // two setter calls in the same tick (draft hydration sets product *and* step)
  // compose instead of the second one reading a stale product.
  const productRef = useRef(product)
  const stepRef = useRef(currentStep)
  productRef.current = product
  stepRef.current = currentStep
  const productsRef = useRef(products)
  productsRef.current = products

  const navigateToStep = useCallback(
    (target, index, { replace = false } = {}) => {
      navigate(applyPath(target.id, index, target.form), { replace })
    },
    [navigate]
  )

  /**
   * Passed to useApplicationDraft: resuming a draft should not push history. A draft
   * names its form and (since products) its product, in loanData.productId; a product
   * since switched off or changed to the other form falls back to the form's built-in one.
   */
  const setSelectedLoanType = useCallback(
    (type, productId) => {
      const form = isLoanType(type) ? type : 'personal'
      const known = productsRef.current
      const next = known.find((entry) => entry.id === productId && entry.form === form) || known.find((entry) => entry.id === form) || getProduct(form)
      productRef.current = next
      navigateToStep(next, stepRef.current, { replace: true })
    },
    [navigateToStep]
  )

  const setCurrentStep = useCallback(
    (index) => {
      stepRef.current = index
      navigateToStep(productRef.current, index, { replace: true })
    },
    [navigateToStep]
  )

  // Normalise bare or unknown URLs (/apply, /apply/personal, a switched-off product, a
  // bad slug) onto the canonical path, carrying router state through so a resumed draft survives.
  useEffect(() => {
    if (awaitingProduct) return
    if (typeParam !== selectedProductId || !isValidStepSlug(selectedLoanType, stepParam)) {
      navigate(applyPath(selectedProductId, isValidStepSlug(selectedLoanType, stepParam) ? currentStep : 0, selectedLoanType), { replace: true, state: location.state })
    }
  }, [awaitingProduct, typeParam, stepParam, selectedProductId, selectedLoanType, currentStep, navigate, location.state])

  return {
    location, confirmChosenProduct, setConfirmChosenProduct, navigate, offered, loanTypes, collateralCatalog, applicantVerification, kycLookups,
    branches, assistedConsentCode, branchId, setBranchId, crbSetting, products, product, awaitingProduct, choosingProduct, selectedProductId,
    selectedLoanType, stepTitles, currentStep, step, stepAt, onApplicantStep, navigateToStep, setSelectedLoanType, setCurrentStep,
  }
}
