import { Landmark } from 'lucide-react'
import { formatKwacha } from '@/domain/loanProducts'
import { acceptsPhotos, readDocument } from '@/domain/documentSlots'
import { presentDocuments } from '@/domain/applicantRules'

/**
 * The Documents step: the product's upload fields, and the note that collateral comes next.
 * Moved verbatim out of WizardStep (WizardSteps.jsx): ctx holds what it read there.
 */
export function makeDocuments(ctx) {
  const { product, renderUploadField, activeData, collateralRule, collateralFrom } = ctx

  /** The upload fields for the product's documents, or a note when it asks for none. */
  const renderProductDocuments = () =>
    product.documents.length ? (
      presentDocuments(product, activeData).map((document) =>
        document.skipped ? (
          <div key={document.slot} className="rounded-md border border-dashed bg-muted/30 px-4 py-3 text-sm">
            <p className="font-medium text-foreground">{document.label}</p>
            <p className="mt-0.5 text-muted-foreground">{document.skipped}</p>
          </div>
        ) : renderUploadField(
          document.label,
          document.slot,
          readDocument(activeData.documents, document.slot),
          document.required,
          acceptsPhotos(document.slot) ? 'application/pdf,image/*' : '.pdf',
          `documents.${document.slot}`,
          document.slot === 'passportPhoto',
          document.description
        )
      )
    ) : (
      <p className="text-sm text-muted-foreground md:col-span-2">This loan doesn’t need any documents from you.</p>
    )

  // Said on the documents step, so collateral proof isn't looked for here.
  const collateralNext =
    collateralRule !== 'none' || collateralFrom ? (
      <p className="flex items-start gap-2 rounded-md bg-accent/60 px-4 py-3 text-sm text-accent-foreground md:col-span-2">
        <Landmark className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
        <span>
          {collateralFrom ? `Loans of ${formatKwacha(collateralFrom)} or more need collateral.` : `This loan ${collateralRule === 'required' ? 'needs' : 'can take'} collateral.`} You’ll list what
          you’re pledging, and attach its proof, on the next step.
        </span>
      </p>
    ) : null

  return { renderProductDocuments, collateralNext }
}
