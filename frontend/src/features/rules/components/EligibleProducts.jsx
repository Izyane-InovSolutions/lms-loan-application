import React from "react";
import { Select } from "@/shared/ui/select";

/** The loans a "Not eligible for…" rule rules out: chips, and a picker for the rest. */
export function EligibleProducts({ rule, products, disabled, onChange }) {
  const chosen = rule.products || [];
  const name = (id) => products.find((entry) => entry.id === id)?.name || id;
  return (
    <div className="flex flex-wrap items-center gap-1.5 text-xs">
      <span className="font-medium text-muted-foreground">Not eligible for</span>
      {chosen.map((id) => (
        <span
          key={id}
          className="inline-flex items-center gap-1 rounded-full bg-primary/10 py-0.5 pl-2 pr-1 font-medium text-primary"
        >
          {name(id)}
          {disabled ? null : (
            <button
              type="button"
              onClick={() =>
                onChange({ products: chosen.filter((entry) => entry !== id) })
              }
              aria-label={`Remove ${name(id)}`}
              className="rounded-full px-1 hover:bg-primary/15"
            >
              ×
            </button>
          )}
        </span>
      ))}
      {disabled ? null : (
        <Select
          aria-label="Add a loan this rule rules out"
          value=""
          onChange={(event) =>
            event.target.value &&
            onChange({ products: [...chosen, event.target.value] })
          }
          className="h-7 w-52 text-xs"
        >
          <option value="">{chosen.length ? "Add another loan…" : "Choose the loans…"}</option>
          {products
            .filter((entry) => !chosen.includes(entry.id))
            .map((entry) => (
              <option key={entry.id} value={entry.id}>
                {entry.name}
                {entry.enabled ? "" : " (off)"}
              </option>
            ))}
        </Select>
      )}
    </div>
  );
}

