import React from "react";
import { RuleEditor } from "./RuleEditor";
import { ruleMatches } from "../lib/policy";
import { ChevronDown, ChevronRight, Copy, Plus, Trash2 } from "lucide-react";
import { Button } from "@/shared/ui/button";
import { Input } from "@/shared/ui/input";
import { Select } from "@/shared/ui/select";
import { cn } from "@/shared/lib/utils";
import { PRODUCTS, PRODUCT_KEYS } from "@/domain/creditRules";
import { StatusToggle } from "./parts";

/** One editable policy: its name, product and on/off, then its rules. */
export function PolicyEditor({
  policy,
  products,
  filter,
  collapsed,
  onToggleCollapsed,
  onDuplicate,
  onDuplicateRule,
  onChangeName,
  onChangeProduct,
  onToggle,
  onRemove,
  onRuleChange,
  onRuleRemove,
  onAddRule,
}) {
  const enabledCount = policy.rules.filter((rule) => rule.enabled).length;
  // When the policy is off the whole card is locked: only its own toggle stays live.
  const locked = !policy.enabled;
  return (
    <div
      className={cn(
        "overflow-hidden rounded-xl border-2 bg-card shadow-sm",
        locked && "opacity-60",
      )}
    >
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2 border-b-2 border-primary/20 bg-primary/5 px-4 py-3.5">
        <Button
          variant="ghost"
          size="icon"
          onClick={onToggleCollapsed}
          aria-expanded={!collapsed}
          aria-label={collapsed ? "Expand policy" : "Collapse policy"}
          title={collapsed ? "Expand" : "Collapse"}
          className="h-9 w-9"
        >
          {collapsed ? <ChevronRight /> : <ChevronDown />}
        </Button>
        <Input
          aria-label="Policy name"
          value={policy.name}
          onChange={(event) => onChangeName(event.target.value)}
          disabled={locked}
          className="h-9 max-w-xs flex-1 text-base font-semibold"
        />
        <Select
          aria-label="Applies to"
          value={policy.product}
          onChange={(event) => onChangeProduct(event.target.value)}
          disabled={locked}
          className="h-9 w-32 text-sm"
        >
          {PRODUCT_KEYS.map((key) => (
            <option key={key} value={key}>
              {PRODUCTS[key]}
            </option>
          ))}
        </Select>
        <span className="text-xs text-muted-foreground">
          {enabledCount} of {policy.rules.length}{" "}
          {policy.rules.length === 1 ? "rule" : "rules"} on
        </span>
        <div className="ml-auto flex items-center gap-2">
          <StatusToggle
            enabled={policy.enabled}
            onToggle={onToggle}
            label="policy"
          />
          <Button
            variant="ghost"
            size="icon"
            onClick={onDuplicate}
            aria-label="Duplicate policy"
            title="Duplicate policy"
            className="h-9 w-9 text-muted-foreground"
          >
            <Copy />
          </Button>
          <Button
            variant="ghost"
            size="icon"
            onClick={onRemove}
            aria-label="Delete policy"
            title="Delete policy"
            className="h-9 w-9 text-muted-foreground hover:text-destructive disabled:opacity-40"
          >
            <Trash2 />
          </Button>
        </div>
      </div>
      {collapsed ? null : (
        <>
          <ul className="divide-y">
            {policy.rules.length === 0 ? (
              <li className="px-4 py-6 text-center text-sm text-muted-foreground">
                No rules in this policy yet.
              </li>
            ) : (
              policy.rules.map((rule, ri) =>
                filter && !ruleMatches(rule, filter) ? null : (
                  <RuleEditor
                    key={rule.id}
                    onDuplicate={() => onDuplicateRule(ri)}
                    rule={rule}
                    product={policy.product}
                    products={products}
                    policyEnabled={policy.enabled}
                    onChange={(changes) => onRuleChange(ri, changes)}
                    onRemove={() => onRuleRemove(ri)}
                  />
                ),
              )
            )}
          </ul>
          <div className="border-t p-3">
            <Button
              variant="ghost"
              size="sm"
              onClick={onAddRule}
              disabled={locked}
            >
              <Plus />
              Add a rule
            </Button>
          </div>
        </>
      )}
    </div>
  );
}

