import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { validateStep, validatePassportFile, validatePdfFile } from '../src/features/apply/validation.js'
import { businessInitial, personalInitial } from '../src/features/apply/formDefaults.js'
import { DEFAULT_COLLATERAL_CATALOG } from '../src/domain/collateral.js'
import { getProduct } from '../src/domain/loanProducts.js'

// The wizard's step checks, pinned as they were when they lived in the page. Dates are fixed:
// "today" is 15 June 2026.
const NRC_MESSAGE = 'NRC must be 6 digits, slash, 2 digits, slash, then 1–2 digits.'
const EMAIL_MESSAGE = 'Enter a valid email address, e.g. name@example.com.'
const AGE_MESSAGE = 'Age must be between 18 and 65.'

const clone = (value) => JSON.parse(JSON.stringify(value))
const file = (name, type, size = 1000) => ({ name, type, size })
const pdf = (size) => file('statement.pdf', 'application/pdf', size)

const stateFor = (form, overrides = {}) => ({
  product: getProduct(form),
  loanData: { amount: 5000, tenure: 6, income: '', commitments: '' },
  personalData: clone(personalInitial),
  businessData: clone(businessInitial),
  match: { status: 'idle' },
  eligibility: { status: 'unknown' },
  missingDocuments: [],
  collateralCatalog: DEFAULT_COLLATERAL_CATALOG,
  ...overrides,
})

const personal = (overrides) => stateFor('personal', overrides)
const business = (overrides) => stateFor('business', overrides)

// A personal applicant with every field of the first step filled in.
const filledPersonal = () => {
  const state = personal()
  Object.assign(state.personalData.personalInfo, {
    firstName: 'Mary', surname: 'Banda', phone: '977123456', email: 'mary@example.com',
    nrc: '123456/10/1', gender: 'Female', maritalStatus: 'Single', birthDate: '1990-01-01',
  })
  state.personalData.employmentInfo.nationality = 'Zambia'
  return state
}

const filledBusiness = () => {
  const state = business()
  Object.assign(state.businessData.businessInfo, {
    companyName: 'Acme Ltd', tpin: '1234567890', businessType: 'Corporation', establishedDate: '2015-01-01',
    natureOfBusiness: 'Retail', registeredOffice: 'Cairo Road', purposeOfLoan: 'Stock',
  })
  return state
}

beforeEach(() => {
  vi.useFakeTimers()
  vi.setSystemTime(new Date('2026-06-15T12:00:00'))
})
afterEach(() => vi.useRealTimers())

describe('age of the applicant', () => {
  const birthDateError = (birthDate) => {
    const state = filledPersonal()
    state.personalData.personalInfo.birthDate = birthDate
    return validateStep('personal-information', state)['personalInfo.birthDate']
  }

  it('refuses a date of birth that makes the applicant younger than 18', () => {
    expect(birthDateError('2008-06-16')).toBe(AGE_MESSAGE) // turns 18 tomorrow
    expect(birthDateError('2020-01-01')).toBe(AGE_MESSAGE)
  })

  it('refuses a date of birth that makes the applicant older than 65', () => {
    expect(birthDateError('1960-06-15')).toBe(AGE_MESSAGE) // 66 today
    expect(birthDateError('1950-01-01')).toBe(AGE_MESSAGE)
  })

  it('accepts an applicant aged exactly 18 today, and one aged 65', () => {
    expect(birthDateError('2008-06-15')).toBeUndefined() // 18 today
    expect(birthDateError('2008-06-14')).toBeUndefined()
    expect(birthDateError('1961-06-15')).toBeUndefined() // 65 today
    expect(birthDateError('1960-06-16')).toBeUndefined() // 66 tomorrow: still 65
  })

  it('counts a leap-day birthday as reached on 28 February', () => {
    vi.setSystemTime(new Date('2026-02-28T12:00:00'))
    expect(birthDateError('2008-02-29')).toBeUndefined()
    expect(birthDateError('2008-03-01')).toBe(AGE_MESSAGE)
  })

  it('refuses a date that is not a date, and asks for a missing one', () => {
    expect(birthDateError('not-a-date')).toBe(AGE_MESSAGE)
    expect(birthDateError('')).toBe('Birth date is required.')
  })

  it('applies the same rule to a business applicant’s director', () => {
    const errorFor = (birthDate) => {
      const state = filledBusiness()
      state.businessData.directorInfo.applicantBirthDate = birthDate
      return validateStep('directors-applicant', state)['directorInfo.applicantBirthDate']
    }
    expect(errorFor('2008-06-16')).toBe(AGE_MESSAGE)
    expect(errorFor('1960-06-15')).toBe(AGE_MESSAGE)
    expect(errorFor('2008-06-15')).toBeUndefined()
    expect(errorFor('1961-06-15')).toBeUndefined()
    expect(errorFor('')).toBe('Applicant birth date is required.')
  })
})

describe('personal applicant, first step', () => {
  it('accepts a complete step', () => {
    expect(validateStep('personal-information', filledPersonal())).toEqual({})
  })

  it('asks for every missing answer', () => {
    expect(validateStep('personal-information', personal())).toEqual({
      'personalInfo.firstName': 'First name is required.',
      'personalInfo.surname': 'Surname is required.',
      'personalInfo.phone': 'Phone is required.',
      'personalInfo.email': 'Email is required.',
      'employmentInfo.nationality': 'Nationality is required.',
      'personalInfo.nrc': 'NRC is required.',
      'personalInfo.gender': 'Gender is required.',
      'personalInfo.maritalStatus': 'Marital status is required.',
      'personalInfo.birthDate': 'Birth date is required.',
    })
  })

  it('refuses a malformed phone, email and NRC', () => {
    const state = filledPersonal()
    Object.assign(state.personalData.personalInfo, { phone: '12345', email: 'mary@example', nrc: '12345/10/1' })
    expect(validateStep('personal-information', state)).toEqual({
      'personalInfo.phone': 'Enter 9 digits.',
      'personalInfo.email': EMAIL_MESSAGE,
      'personalInfo.nrc': NRC_MESSAGE,
    })
  })

  it('asks a non-Zambian for a passport number instead of an NRC', () => {
    const state = filledPersonal()
    state.personalData.employmentInfo.nationality = 'Malawi'
    state.personalData.personalInfo.nrc = ''
    expect(validateStep('personal-information', state)).toEqual({
      'personalInfo.passportNumber': 'Enter your passport number: 6 to 12 letters and numbers.',
    })
    state.personalData.personalInfo.passportNumber = 'AB12345'
    expect(validateStep('personal-information', state)).toEqual({})
  })

  it('checks nothing on a step that is not the applicant’s', () => {
    expect(validateStep('review', personal())).toEqual({})
  })
})

describe('personal applicant, residence and employment', () => {
  it('asks for every missing answer', () => {
    expect(validateStep('residence-employment', personal())).toEqual({
      'employmentInfo.residentialAddress': 'Residential address is required.',
      'employmentInfo.occupation': 'Choose your occupation.',
      'employmentInfo.employerName': 'Employer name is required.',
      'employmentInfo.principalObjectiveOfLoan': 'Principal objective of loan is required.',
      'employmentInfo.nextOfKinName': 'Next of kin name is required.',
      'employmentInfo.nextOfKinPhone': 'Next of kin phone is required.',
      'employmentInfo.nextOfKinEmail': 'Next of kin email is required.',
      'employmentInfo.nextOfKinRelationship': 'Relationship is required.',
    })
  })

  it('refuses a malformed next of kin phone and email', () => {
    const state = personal()
    Object.assign(state.personalData.employmentInfo, { nextOfKinPhone: '1', nextOfKinEmail: 'nope' })
    const errors = validateStep('residence-employment', state)
    expect(errors['employmentInfo.nextOfKinPhone']).toBe('Enter 9 digits.')
    expect(errors['employmentInfo.nextOfKinEmail']).toBe(EMAIL_MESSAGE)
  })

  it('asks for the employer of someone in employment', () => {
    const state = personal()
    state.personalData.employmentInfo.occupation = 'Employed'
    expect(validateStep('residence-employment', state)['employmentInfo.employerName']).toBe('Employer name is required.')
  })
})

describe('business applicant', () => {
  it('asks for every missing business answer', () => {
    expect(validateStep('business-information', business())).toEqual({
      'businessInfo.companyName': 'Company name is required.',
      'businessInfo.tpin': 'The company TPIN is required.',
      'businessInfo.businessType': 'Type of business is required.',
      'businessInfo.establishedDate': 'Established date is required.',
      'businessInfo.natureOfBusiness': 'Nature of business is required.',
      'businessInfo.registeredOffice': 'Registered office is required.',
      'businessInfo.purposeOfLoan': 'Purpose of loan is required.',
    })
  })

  it('refuses a TPIN that is not 10 digits, and accepts one that is', () => {
    const state = filledBusiness()
    state.businessData.businessInfo.tpin = '12345'
    expect(validateStep('business-information', state)).toEqual({ 'businessInfo.tpin': 'A TPIN is 10 digits.' })
    state.businessData.businessInfo.tpin = ' 1234567890 '
    expect(validateStep('business-information', state)).toEqual({})
  })

  it('asks for each director’s details and refuses malformed ones', () => {
    const state = filledBusiness()
    state.businessData.businessInfo.businessType = 'Corporation'
    expect(validateStep('directors-applicant', state)).toMatchObject({
      'directorInfo.directors[0].name': 'Director 1 name is required.',
      'directorInfo.directors[0].phone': 'Director 1 phone is required.',
      'directorInfo.directors[0].email': 'Director 1 email is required.',
      'directorInfo.directors[0].nrc': 'Director 1 NRC is required.',
      'directorInfo.applicantFirstName': 'Applicant first name is required.',
      'directorInfo.applicantLastName': 'Applicant last name is required.',
      'directorInfo.applicantPhone': 'Applicant phone is required.',
      'directorInfo.applicantEmail': 'Applicant email is required.',
      'directorInfo.applicantNrc': 'Applicant NRC is required.',
      'directorInfo.applicantGender': 'Applicant gender is required.',
      'directorInfo.applicantMaritalStatus': 'Applicant marital status is required.',
      'directorInfo.applicantAddress': 'Applicant address is required.',
      'directorInfo.applicantPosition': 'Choose the applicant’s position.',
      'directorInfo.applicantNationality': 'Applicant nationality is required.',
    })
    state.businessData.directorInfo.directors = [{ name: 'A', phone: '1', email: 'x', nrc: '1' }]
    Object.assign(state.businessData.directorInfo, { applicantPhone: '1', applicantEmail: 'x', applicantNrc: '1' })
    const errors = validateStep('directors-applicant', state)
    expect(errors['directorInfo.directors[0].phone']).toBe('Enter 9 digits.')
    expect(errors['directorInfo.directors[0].email']).toBe(EMAIL_MESSAGE)
    expect(errors['directorInfo.directors[0].nrc']).toBe(NRC_MESSAGE)
    expect(errors['directorInfo.applicantPhone']).toBe('Enter 9 digits.')
    expect(errors['directorInfo.applicantEmail']).toBe(EMAIL_MESSAGE)
    expect(errors['directorInfo.applicantNrc']).toBe(NRC_MESSAGE)
  })

  it('refuses more directors than the business type has', () => {
    const state = filledBusiness()
    state.businessData.businessInfo.businessType = 'Sole Proprietorship'
    state.businessData.directorInfo.directors = [{ name: 'A' }, { name: 'B' }]
    const errors = validateStep('directors-applicant', state)
    expect(errors['directorInfo.directors[1].name']).toBe('A sole proprietorship has one owner. Remove the others.')
  })

  it('asks for a passport number from a non-Zambian applicant', () => {
    const state = filledBusiness()
    state.businessData.directorInfo.applicantNationality = 'Malawi'
    expect(validateStep('directors-applicant', state)['directorInfo.applicantPassportNumber'])
      .toBe('Enter the applicant’s passport number: 6 to 12 letters and numbers.')
  })
})

describe('loan terms', () => {
  it('asks the applicant to choose a loan while the product is still to be matched', () => {
    const matching = { ...getProduct('personal'), matching: true, loanType: 'personal' }
    expect(validateStep('loan-terms', personal({ product: matching }))['loanData.product'])
      .toBe('Choose one of the loans you qualify for.')
    const none = { status: 'ready', products: [{ status: 'ineligible', canContinue: false }] }
    expect(validateStep('loan-terms', personal({ product: matching, match: none }))['loanData.product'])
      .toBe('None of our loans fit yet. Put right what’s listed below, then choose one.')
    const continuable = { status: 'ready', products: [{ status: 'ineligible', canContinue: true }] }
    expect(validateStep('loan-terms', personal({ product: matching, match: continuable }))['loanData.product'])
      .toBe('Replace the document listed below, or choose “Continue anyway” on a loan.')
  })

  it('refuses a loan the applicant is ineligible for, with the reason', () => {
    const state = personal({ eligibility: { status: 'ineligible', reason: 'Income too low.' } })
    expect(validateStep('loan-terms', state)['loanData.income']).toBe('Income too low.')
  })

  it('names the documents a chosen product needs that are still missing', () => {
    const state = personal({ missingDocuments: [{ label: 'Payslip' }, { label: 'Bank statement' }] })
    expect(validateStep('loan-terms', state)['documents.missing'])
      .toBe(`The ${state.product.name} also needs: Payslip, Bank statement. Add them on the Documents step.`)
    const one = personal({ missingDocuments: [{ label: 'Payslip' }] })
    expect(validateStep('loan-terms', one)['documents.missing']).toMatch(/Add it on the Documents step\.$/)
  })
})

describe('documents', () => {
  it('asks for each required document, by slot and label', () => {
    expect(validateStep('documents', personal())).toEqual({
      'documents.payslips': 'Latest three payslips is required.',
      'documents.bankStatements': 'Bank statements (3 months) is required.',
      'documents.nrcCopy': 'NRC copy is required.',
      'documents.tpin': 'TPIN certificate is required.',
      'documents.passportPhoto': 'Passport-sized photo is required.',
    })
  })

  it('checks the type and size of a product document, by what the slot takes', () => {
    const state = personal()
    Object.assign(state.personalData.documents, {
      payslips: file('p.png', 'image/png'),
      bankStatements: pdf(5 * 1024 * 1024),
      nrcCopy: pdf(10),
      tpin: pdf(10),
      passportPhoto: file('p.txt', 'text/plain'),
    })
    expect(validateStep('documents', state)).toEqual({
      'documents.payslips': 'Not a valid format. PDF only.',
      'documents.bankStatements': 'File must be 4 MB or smaller.',
      'documents.passportPhoto': 'Not a valid format. PDF or image only.',
    })
    state.personalData.documents.passportPhoto = file('p.jpg', 'image/jpeg', 4 * 1024 * 1024)
    expect(validateStep('documents', state)['documents.passportPhoto']).toBe('File must be 3 MB or smaller.')
  })

  it('checks documents only on the documents step', () => {
    expect(validateStep('review', personal())).toEqual({})
  })

  it('asks a business for each director’s NRC and passport photo', () => {
    const state = business()
    state.businessData.documents.directorUploads = [{ nrc: null, passportPhoto: null }]
    const errors = validateStep('documents', state)
    expect(errors['documents.directorUploads[0].nrc']).toBe('Director 1 NRC is required.')
    expect(errors['documents.directorUploads[0].passportPhoto']).toBe('Director 1 passport photo is required.')
  })

  it('refuses a director’s documents of the wrong type or size', () => {
    const state = business()
    state.businessData.documents.directorUploads = [{ nrc: file('nrc.png', 'image/png'), passportPhoto: file('p.txt', 'text/plain') }]
    const errors = validateStep('documents', state)
    expect(errors['documents.directorUploads[0].nrc']).toBe('Not a valid format. PDF only.')
    expect(errors['documents.directorUploads[0].passportPhoto']).toBe('Not a valid format. PDF or image only.')
    state.businessData.documents.directorUploads = [{ nrc: pdf(5 * 1024 * 1024), passportPhoto: file('p.jpg', 'image/jpeg', 4 * 1024 * 1024) }]
    const big = validateStep('documents', state)
    expect(big['documents.directorUploads[0].nrc']).toBe('File must be 4 MB or smaller.')
    expect(big['documents.directorUploads[0].passportPhoto']).toBe('File must be 3 MB or smaller.')
  })
})

describe('file checks', () => {
  it('accepts no file, a PDF within 4 MB, and refuses the rest', () => {
    expect(validatePdfFile(null)).toBe('')
    expect(validatePdfFile(pdf(4 * 1024 * 1024))).toBe('')
    expect(validatePdfFile(file('a.PDF', '', 10))).toBe('')
    expect(validatePdfFile(file('a.docx', 'application/msword'))).toBe('Not a valid format. PDF only.')
    expect(validatePdfFile(pdf(4 * 1024 * 1024 + 1))).toBe('File must be 4 MB or smaller.')
  })

  it('accepts a PDF or a JPEG or PNG image within 3 MB, and refuses the rest', () => {
    expect(validatePassportFile(null)).toBe('')
    expect(validatePassportFile(file('p.jpg', 'image/jpeg', 3 * 1024 * 1024))).toBe('')
    expect(validatePassportFile(file('p.PNG', '', 10))).toBe('')
    expect(validatePassportFile(pdf(10))).toBe('')
    expect(validatePassportFile(file('p.txt', 'text/plain'))).toBe('Not a valid format. PDF or image only.')
    expect(validatePassportFile(file('p.jpg', 'image/jpeg', 3 * 1024 * 1024 + 1))).toBe('File must be 3 MB or smaller.')
  })
})

describe('loan terms: affordability, guarantors and collateral', () => {
  const withGuarantors = { ...getProduct('personal'), guarantors: { requirement: 'required' } }
  const withCollateral = (rules) => ({ ...getProduct('personal'), collateral: { requirement: 'required', requiredFrom: null, types: [], mustCover: false, ...rules } })
  const guarantor = { name: 'Joe Phiri', nrc: '123456/78/9', phone: '977123456', relationship: 'Friend', address: 'Lusaka' }

  it('asks for the income when nothing is known of it, and gives the eligibility reason first', () => {
    expect(validateStep('loan-terms', personal())['loanData.income']).toBe('Enter your net pay so we can check what you qualify for.')
    const ineligible = personal({ eligibility: { status: 'ineligible', reason: 'Income too low.' } })
    expect(validateStep('loan-terms', ineligible)['loanData.income']).toBe('Income too low.')
  })

  it('says when the instalment is beyond the budget', () => {
    const state = personal({ loanData: { amount: 50000, tenure: 1, income: '1000', commitments: '' } })
    expect(validateStep('loan-terms', state)['loanData.income']).toMatch(/^At K50,000 over 1 months the instalment is K.+, more than your budget of K400 a month\./)
  })

  it('does not check affordability on other steps', () => {
    expect(validateStep('documents', personal())['loanData.income']).toBeUndefined()
  })

  it('asks for a guarantor when the product requires one, and checks each one named', () => {
    expect(validateStep('loan-terms', personal({ product: withGuarantors }))['guarantors'])
      .toBe('This loan needs a guarantor. Add someone who will repay if you can’t.')
    const state = personal({ product: withGuarantors })
    state.personalData.guarantors = [{ name: 'Jo', nrc: '1', phone: '1', relationship: 'Nobody', address: '' }]
    const errors = validateStep('loan-terms', state)
    expect(errors['guarantors.0.name']).toBe('Enter their full name.')
    expect(errors['guarantors.0.nrc']).toBe('Enter their NRC as 123456/78/9.')
    expect(errors['guarantors.0.phone']).toBe('Enter their 9-digit phone number.')
    expect(errors['guarantors.0.relationship']).toBe('Choose how they know you.')
    expect(errors['guarantors.0.address']).toBe('Enter where they live.')
    state.personalData.guarantors = [guarantor]
    expect(validateStep('loan-terms', state)).not.toHaveProperty('guarantors.0.name')
  })

  it('asks nothing of guarantors on other steps, or while a loan is still to be chosen', () => {
    expect(validateStep('documents', personal({ product: withGuarantors }))).not.toHaveProperty('guarantors')
    const matching = { ...withGuarantors, matching: true, loanType: 'personal' }
    expect(validateStep('loan-terms', personal({ product: matching }))).not.toHaveProperty('guarantors')
  })

  it('asks for collateral when the product requires it, and checks each item pledged', () => {
    const product = withCollateral()
    expect(validateStep('loan-terms', personal({ product })).collateral)
      .toBe('This loan needs collateral. Add at least one item you are pledging.')
    const state = personal({ product })
    state.personalData.collateral.items = [{ code: 'NOPE', description: 'x', value: 0 }]
    const errors = validateStep('loan-terms', state)
    expect(errors['collateral.items.0.code']).toBe('Choose what you are pledging.')
    expect(errors['collateral.items.0.description']).toBe('Describe the item, e.g. make and registration, or plot number.')
    expect(errors['collateral.items.0.value']).toBe('Enter its estimated value in kwacha.')
  })

  it('asks for collateral only from the amount the product says', () => {
    const product = withCollateral({ requirement: 'amount', requiredFrom: 10000 })
    expect(validateStep('loan-terms', personal({ product, loanData: { amount: 9999, tenure: 6 } }))).not.toHaveProperty('collateral')
    expect(validateStep('loan-terms', personal({ product, loanData: { amount: 10000, tenure: 6 } }))).toHaveProperty('collateral')
  })

  it('asks the pledges to cover the loan when the product says so', () => {
    const state = personal({ product: withCollateral({ mustCover: true }), loanData: { amount: 5000, tenure: 6 } })
    state.personalData.collateral.items = [{ code: 'MV-CAR', description: 'Toyota Hilux', value: 1000 }]
    expect(validateStep('loan-terms', state).collateral).toMatch(/^The collateral’s lending value must reach the loan amount, K5,000\. After haircuts and loan-to-value it comes to K.+\.$/)
  })

  it('checks each proof attached to a pledge', () => {
    const state = personal({ product: withCollateral(), loanData: { amount: 1000, tenure: 6, income: '5000', commitments: '' } })
    state.personalData.collateral.items = [{ code: 'MV-CAR', description: 'Toyota Hilux', value: 90000 }]
    state.personalData.documents.collateral = [[pdf(10), file('proof.txt', 'text/plain')]]
    expect(validateStep('loan-terms', state)).toEqual({ 'documents.collateral.0': 'Not a valid format. PDF or image only.' })
    state.personalData.documents.collateral = [[pdf(10)]]
    expect(validateStep('loan-terms', state)).toEqual({})
  })

  it('checks nothing of collateral when the product asks none', () => {
    const state = personal()
    state.personalData.collateral.items = [{ code: 'NOPE' }]
    expect(validateStep('loan-terms', state)).not.toHaveProperty('collateral.items.0.code')
  })
})

describe('business applicant: position', () => {
  it('asks the applicant to say what "Other" is', () => {
    const state = filledBusiness()
    state.businessData.directorInfo.applicantPosition = 'Other'
    expect(validateStep('directors-applicant', state)['directorInfo.applicantPositionOther']).toBe('Say what the applicant’s position is.')
    state.businessData.directorInfo.applicantPositionOther = 'Treasurer'
    expect(validateStep('directors-applicant', state)).not.toHaveProperty('directorInfo.applicantPositionOther')
    state.businessData.directorInfo.applicantPosition = 'Director'
    state.businessData.directorInfo.applicantPositionOther = ''
    expect(validateStep('directors-applicant', state)).not.toHaveProperty('directorInfo.applicantPositionOther')
  })
})
