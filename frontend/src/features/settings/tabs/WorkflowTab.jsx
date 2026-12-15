import React from "react"
import { Link } from "react-router-dom"
import { Input } from "@/shared/ui/input"
import { Toggle, SaveBar, useSettingGroup } from "../components/settingsKit"
import { Field, FormError, Panel } from "@/shared/ui/workspace"

/** Where a setting went: the Workflow editor, which owns the flow now. */
export function WorkflowPointer({ children }) {
  return (
    <p className="text-sm text-muted-foreground">
      {children}{" "}
      <Link to="/admin/workflow" className="text-primary hover:underline">
        Workflow
      </Link>
      .
    </p>
  );
}

export function WorkflowTab({ settings, notify }) {
  const workflow = useSettingGroup("workflow", settings.workflow, notify);
  const offers = useSettingGroup("offers", settings.offers, notify);
  const prescreen = useSettingGroup("prescreen", settings.prescreen, notify);
  const customer = useSettingGroup(
    "customerOptions",
    settings.customerOptions,
    notify,
  );
  return (
    <div className="space-y-6">
      <Panel title="Credit decisions">
        <div className="space-y-5">
          <WorkflowPointer>
            Who decides, and whether a second approver is needed (four-eyes), is
            set on each action in the
          </WorkflowPointer>
          <Field
            id="sla-days"
            label="Target days to a decision"
            hint="Open cases older than this are flagged, and officers get a daily reminder."
          >
            <Input
              id="sla-days"
              type="number"
              min="1"
              max="60"
              value={workflow.value.slaDays}
              onChange={(event) =>
                workflow.set({ slaDays: event.target.value })
              }
            />
          </Field>
          <Toggle
            id="require-legal-review"
            label="Legal sign-off before approval"
            description="A secured loan can't be approved until a legal officer has verified each collateral item and its proof documents on the case's Collateral tab, with no issue left open. Unsecured loans have nothing to check."
            checked={workflow.value.requireLegalReview !== false}
            onChange={(requireLegalReview) => workflow.set({ requireLegalReview })}
          />
          <Toggle
            id="require-valuation"
            label="Collateral valued in Appraisal"
            description="A secured loan stays in Appraisal until every collateral item has a valuation recorded on its Collateral tab, and can't be recommended or approved without one. Unsecured loans skip Appraisal."
            checked={workflow.value.requireValuation !== false}
            onChange={(requireValuation) => workflow.set({ requireValuation })}
          />
          <p className="text-sm text-muted-foreground">
            How much each person may approve is now set per user on the{" "}
            <Link to="/admin/users" className="text-primary hover:underline">
              Team
            </Link>{" "}
            page, as a minimum and maximum on their profile.
          </p>
        </div>
        <FormError message={workflow.error} />
        <SaveBar
          dirty={workflow.dirty}
          saving={workflow.saving}
          onSave={() => workflow.save()}
        />
      </Panel>
      <Panel title="Offers">
        <div className="space-y-5">
          <WorkflowPointer>
            Whether the customer accepts an offer before payout is the Offer
            state in the
          </WorkflowPointer>
          <Toggle
            id="require-signature"
            label="Accepting means signing"
            description="The customer reads the offer letter and signs it (drawn or typed): online once signed in, or in person on a staff device with a code read back. Signed copies, with a signature record page, are kept with the case."
            checked={offers.value.requireSignature !== false}
            onChange={(requireSignature) => offers.set({ requireSignature })}
          />
          <Field
            id="offer-days"
            label="Days to accept"
            hint="An offer not accepted in time lapses and the customer is told."
          >
            <Input
              id="offer-days"
              type="number"
              min="1"
              max="90"
              value={offers.value.expiryDays}
              onChange={(event) =>
                offers.set({ expiryDays: event.target.value })
              }
            />
          </Field>
        </div>
        <FormError message={offers.error} />
        <SaveBar
          dirty={offers.dirty}
          saving={offers.saving}
          onSave={() => offers.save()}
        />
      </Panel>
      <Panel title="Automatic decisions">
        <Toggle
          id="auto-decline"
          label="Decline automatically when a rule says decline"
          description="Off: an officer reviews every case. On: the applicant is declined with no human review, which the Data Protection Act lets them challenge — use with care."
          checked={prescreen.value.autoDecline}
          onChange={(autoDecline) => prescreen.set({ autoDecline })}
        />
        <FormError message={prescreen.error} />
        <SaveBar
          dirty={prescreen.dirty}
          saving={prescreen.saving}
          onSave={() => prescreen.save()}
        />
      </Panel>
      <Panel title="Applicant experience">
        <Toggle
          id="help-with-finishing"
          label="Help with finishing"
          description="Applicants see a notice that the team may view their unfinished application and contact them to help finish it. They don’t choose. Off: unfinished applications stay private and staff can’t contact the applicant."
          checked={customer.value.helpWithFinishing !== false}
          onChange={(helpWithFinishing) => customer.set({ helpWithFinishing })}
        />
        <Toggle
          id="verify-at-start"
          label="Confirm it’s them with a code"
          description="Before their application is saved, applicants enter a code sent to their email, or by text when an SMS provider is set up (Notifications). Guards against applications in someone else’s name. Agents’ customers confirm with their own code at submission instead."
          checked={customer.value.verifyAtStart !== false}
          onChange={(verifyAtStart) => customer.set({ verifyAtStart })}
        />
        <Toggle
          id="prefill-from-last-loan"
          label="Fill from their last loan"
          description="Once an applicant has confirmed it’s them with a code, offer to fill the form from their most recent application here (or in the LMS). They choose; documents are always uploaded afresh. Customer records (KYC), when set up, come first."
          checked={customer.value.prefillFromLastLoan !== false}
          onChange={(prefillFromLastLoan) => customer.set({ prefillFromLastLoan })}
        />
        <Toggle
          id="assisted-consent-code"
          label="Customer code when an agent applies"
          description="When staff fill in an application for a customer, the customer reads back a code we email them, as proof they agree. Off: the agent ticks a box confirming the customer agrees, recorded against the agent’s name, with no proof from the customer."
          checked={customer.value.assistedConsentCode !== false}
          onChange={(assistedConsentCode) => customer.set({ assistedConsentCode })}
        />
        <FormError message={customer.error} />
        <SaveBar
          dirty={customer.dirty}
          saving={customer.saving}
          onSave={() => customer.save()}
        />
      </Panel>
    </div>
  );
}
