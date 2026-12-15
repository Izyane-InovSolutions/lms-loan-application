import React from "react";
import { Badge } from "@/shared/ui/badge";
import { cn } from "@/shared/lib/utils";
import { OUTCOMES, PRODUCTS, describeCondition, isEligibilityRule } from "@/domain/creditRules";
import { StatusBadge, OUTCOME_TONE } from "./parts";

/** Read-only policy view for officers and sales managers. */
export function PolicyReadOnly({ policy, products = [] }) {
  return (
    <div
      className={cn(
        "overflow-hidden rounded-xl border bg-card shadow-sm",
        !policy.enabled && "opacity-60",
      )}
    >
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2 border-b bg-muted/40 px-4 py-3">
        <span className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
          Policy
        </span>
        <span className="text-sm font-semibold text-foreground">
          {policy.name}
        </span>
        <Badge variant="outline">{PRODUCTS[policy.product]}</Badge>
        <div className="ml-auto">
          <StatusBadge enabled={policy.enabled} />
        </div>
      </div>
      <ul className="divide-y">
        {policy.rules.map((rule) => (
          <li
            key={rule.id}
            className={cn(
              "grid gap-2 px-4 py-3 text-sm lg:grid-cols-[minmax(0,2.2fr)_minmax(0,1fr)_minmax(0,2fr)_auto]",
              !rule.enabled && "opacity-50",
            )}
          >
            <span className="text-foreground">{describeCondition(rule)}</span>
            <span className={cn("font-medium", OUTCOME_TONE[rule.outcome])}>
              {isEligibilityRule(rule)
                ? `Not eligible for ${(rule.products || []).map((id) => products.find((entry) => entry.id === id)?.name || id).join(", ")}`
                : OUTCOMES[rule.outcome].label}
            </span>
            <span className="text-muted-foreground">{rule.message}</span>
            <div className="lg:justify-self-end">
              <StatusBadge enabled={rule.enabled} />
            </div>
          </li>
        ))}
        {policy.rules.length === 0 ? (
          <li className="px-4 py-3 text-sm text-muted-foreground">No rules.</li>
        ) : null}
      </ul>
    </div>
  );
}

