import React from "react";
import { EligibleProducts } from "./EligibleProducts";
import { Copy, Trash2 } from "lucide-react";
import { Button } from "@/shared/ui/button";
import { Input } from "@/shared/ui/input";
import { Select } from "@/shared/ui/select";
import { cn } from "@/shared/lib/utils";
import { FACTS, OPERATORS, OUTCOMES, factsForProduct, isEligibilityRule } from "@/domain/creditRules";
import { StatusToggle, OUTCOME_TONE } from "./parts";

/** One rule row inside a policy. The product is the policy's, so there is no product chip here. */
export function RuleEditor({
  rule,
  product,
  products = [],
  policyEnabled,
  onChange,
  onRemove,
  onDuplicate,
}) {
  const allowed = factsForProduct(product);
  const fact = allowed[rule.fact] || FACTS[rule.fact];
  // "Not eligible for…": the loans it rules out, and a message the applicant reads.
  const eligibility = isEligibilityRule(rule);
  const operator = OPERATORS[rule.operator];
  // Fields are locked while the rule is off, or while the whole policy is off.
  const locked = !policyEnabled || !rule.enabled;
  return (
    <li
      className={cn(
        "grid grid-cols-[minmax(0,1fr)_auto] gap-x-3 gap-y-2 px-4 py-4 lg:grid-cols-[minmax(0,1fr)_12rem_auto]",
        locked && "bg-muted/50 opacity-60",
      )}
    >
      <div className="min-w-0 space-y-2">
        <div className="grid gap-2 sm:grid-cols-[minmax(0,1.7fr)_minmax(0,1fr)_7rem]">
          <Select
            aria-label="What it checks"
            value={rule.fact}
            onChange={(event) => {
              const next = allowed[event.target.value];
              onChange({
                fact: event.target.value,
                value: next.unit === "boolean" ? false : rule.value,
              });
            }}
            disabled={locked}
            className="h-9 text-sm"
          >
            {Object.entries(allowed).map(([key, entry]) => (
              <option key={key} value={key}>
                {entry.label}
              </option>
            ))}
          </Select>
          <Select
            aria-label="Comparison"
            value={rule.operator}
            onChange={(event) => onChange({ operator: event.target.value })}
            disabled={locked}
            className="h-9 text-sm"
          >
            {Object.entries(OPERATORS).map(([key, entry]) => (
              <option key={key} value={key}>
                {entry.label}
              </option>
            ))}
          </Select>
          {operator?.noValue ? (
            <span />
          ) : fact?.unit === "boolean" ? (
            <Select
              aria-label="Value"
              value={String(rule.value)}
              onChange={(event) =>
                onChange({ value: event.target.value === "true" })
              }
              disabled={locked}
              className="h-9 text-sm"
            >
              <option value="true">yes</option>
              <option value="false">no</option>
            </Select>
          ) : (
            <Input
              aria-label="Value"
              type="number"
              step="any"
              value={rule.value ?? ""}
              onChange={(event) => onChange({ value: event.target.value })}
              disabled={locked}
              className="h-9 text-sm"
            />
          )}
        </div>
        <Input
          aria-label={eligibility ? "Message for the applicant" : "Message for the officer"}
          value={rule.message}
          onChange={(event) => onChange({ message: event.target.value })}
          placeholder={
            eligibility
              ? "What the applicant reads, e.g. Needs net pay of at least K5,000 a month."
              : "What the concern is, in words the officer will read"
          }
          disabled={locked}
          className="h-9 text-sm"
        />
        {eligibility ? (
          <EligibleProducts
            rule={rule}
            products={products.filter(
              (entry) => product === "both" || entry.form === product,
            )}
            disabled={locked}
            onChange={onChange}
          />
        ) : null}
      </div>
      <div className="col-start-1 self-start lg:col-start-auto">
        <Select
          aria-label="Then"
          value={rule.outcome}
          onChange={(event) =>
            onChange({
              outcome: event.target.value,
              ...(event.target.value === "not_eligible" && !rule.products
                ? { products: [] }
                : {}),
            })
          }
          disabled={locked}
          className={cn("h-9 text-sm font-medium", OUTCOME_TONE[rule.outcome])}
        >
          {Object.entries(OUTCOMES).map(([key, entry]) => (
            <option key={key} value={key}>
              Then: {entry.label.toLowerCase()}
            </option>
          ))}
        </Select>
      </div>
      <div className="row-start-1 flex items-center gap-1 self-start lg:row-start-auto">
        <StatusToggle
          enabled={rule.enabled}
          onToggle={(enabled) => onChange({ enabled })}
          label="rule"
          disabled={!policyEnabled}
        />
        <Button
          variant="ghost"
          size="icon"
          onClick={onDuplicate}
          disabled={!policyEnabled}
          aria-label="Duplicate rule"
          title="Duplicate rule"
          className="h-9 w-9 text-muted-foreground disabled:opacity-40"
        >
          <Copy />
        </Button>
        <Button
          variant="ghost"
          size="icon"
          onClick={onRemove}
          disabled={locked}
          aria-label="Delete rule"
          title="Delete rule"
          className="h-9 w-9 text-muted-foreground hover:text-destructive disabled:opacity-40"
        >
          <Trash2 />
        </Button>
      </div>
    </li>
  );
}

