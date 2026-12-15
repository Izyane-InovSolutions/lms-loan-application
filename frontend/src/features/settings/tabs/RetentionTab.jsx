import React from "react"
import { Input } from "@/shared/ui/input"
import { SaveBar, useSettingGroup } from "../components/settingsKit"
import { Field, FormError, Panel } from "@/shared/ui/workspace"

const RETENTION_FIELDS = [
  ["declinedDays", "Declined applications", "Counted from the decision."],
  ["withdrawnDays", "Withdrawn applications", "Counted from the withdrawal."],
  ["expiredDays", "Offers not accepted", "Counted from when the offer lapsed."],
  [
    "disbursedDays",
    "Paid-out loans",
    "Usually kept: these are loan records. Leave empty to keep.",
  ],
  ["auditLogDays", "Audit log entries", "Leave empty to keep the full trail."],
];

export function RetentionTab({ initial, notify }) {
  const group = useSettingGroup("retention", initial, notify);
  return (
    <Panel
      title="How long to keep closed applications"
      description="Past these periods, applications are deleted with their documents during the daily maintenance. Empty keeps them indefinitely."
    >
      <div className="grid gap-5 sm:grid-cols-2 lg:grid-cols-3">
        {RETENTION_FIELDS.map(([key, label, hint]) => (
          <Field
            key={key}
            id={`retention-${key}`}
            label={`${label} (days)`}
            hint={hint}
          >
            <Input
              id={`retention-${key}`}
              type="number"
              min="1"
              placeholder="Keep"
              value={group.value[key] ?? ""}
              onChange={(event) =>
                group.set({
                  [key]: event.target.value === "" ? null : event.target.value,
                })
              }
            />
          </Field>
        ))}
      </div>
      <p className="mt-4 text-sm text-muted-foreground">
        To act on a request from one person — a copy of their data, or erasure —
        use Data requests.
      </p>
      <FormError message={group.error} />
      <SaveBar
        dirty={group.dirty}
        saving={group.saving}
        onSave={() => group.save()}
      />
    </Panel>
  );
}
