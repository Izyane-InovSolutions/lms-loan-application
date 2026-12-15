import React, { useMemo, useState } from 'react'
import { cn } from '@/shared/lib/utils'
import { buildLoanTypes, buildProducts, liveProducts } from '@/domain/loanProducts'
import { buildCollateralCatalog } from '@/domain/collateral'
import { useMarkSettingsStale } from '@/features/settings'
import { Products } from './ProductList.jsx'
import { LoanTypes } from './LoanTypes.jsx'
import { CollateralTypes } from './collateral/CollateralTypes.jsx'
import { CollateralItems } from './collateral/CollateralItems.jsx'

/*
 * Settings → Loan products: the products applicants choose from, each on one of the two
 * application forms, with its pricing, the documents it asks for and the collateral it
 * takes; the collateral types (each with its haircut and loan-to-value) products choose
 * from; and the collateral items applicants pick, each of a type. Saved one product at a
 * time (api/_handlers/settings.js validates each), so editing one never resets another.
 */

export function ProductsTab({ settings, notify }) {
  const markStale = useMarkSettingsStale(), saved = (setter) => (value) => (setter(value), markStale()) // saves skip the cache: mark it stale
  const [section, setSection] = useState('products')
  const [stored, setStored] = useState(settings.products)
  const [loanTypes, setLoanTypes] = useState(() => buildLoanTypes(settings.loanTypes))
  const [catalog, setCatalog] = useState(() => buildCollateralCatalog(settings.collateral))
  const all = useMemo(() => buildProducts(stored), [stored])
  const products = useMemo(() => liveProducts(all), [all]) // deleted products are kept only for their applications: never listed or edited
  const types = catalog.types

  return (
    <div className="space-y-5">
      <div className="flex gap-1 border-b" role="tablist" aria-label="Loan products">
        {[
          ['loanTypes', `Loan categories (${loanTypes.length})`],
          ['products', `Products (${products.length})`],
          ['collateral', `Collateral types (${types.filter((type) => !type.retired).length})`],
          ['collateralItems', `Collateral items (${catalog.items.filter((item) => !item.retired).length})`],
        ].map(([key, label]) => (
          <button
            key={key}
            type="button"
            role="tab"
            aria-selected={section === key}
            onClick={() => setSection(key)}
            className={cn(
              '-mb-px border-b-2 px-3 py-2 text-sm font-medium transition-colors',
              section === key ? 'border-primary text-foreground' : 'border-transparent text-muted-foreground hover:text-foreground'
            )}
          >
            {label}
          </button>
        ))}
      </div>
      {section === 'loanTypes' ? <LoanTypes loanTypes={loanTypes} products={products} onSaved={saved(setLoanTypes)} notify={notify} /> : null}
      {section === 'products' ? <Products products={products} takenIds={all.map((product) => product.id)} loanTypes={loanTypes} types={types} partners={settings.partners?.list || []} onSaved={saved(setStored)} notify={notify} /> : null}
      {section === 'collateral' ? <CollateralTypes catalog={catalog} onSaved={saved(setCatalog)} notify={notify} /> : null}
      {section === 'collateralItems' ? <CollateralItems catalog={catalog} onSaved={saved(setCatalog)} notify={notify} /> : null}
    </div>
  )
}
