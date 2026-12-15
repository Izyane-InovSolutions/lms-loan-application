import { FACTS, describeCondition, factsForProduct } from "@/domain/creditRules";

export const CONFIRM_TEXT = {
  rule: {
    title: "Delete this rule?",
    body: "It is removed from the draft. To pause it without losing it, switch it off instead.",
    action: "Delete rule",
  },
  policy: {
    title: "Delete this policy?",
    body: "The policy and all its rules are removed from the draft. To pause it without losing it, switch it off instead.",
    action: "Delete policy",
  },
  discard: {
    title: "Discard your changes?",
    body: "Unsaved edits and the saved draft are thrown away. The published version stays as it is.",
    action: "Discard",
  },
  restore: {
    title: "Replace your edits?",
    body: "Restoring puts that version into the draft and drops your unsaved edits.",
    action: "Restore as draft",
  },
};

let tempId = 0;
export const nextId = (prefix) => `${prefix}${Date.now()}${(tempId += 1)}`;

/** A blank rule using the first fact valid for the policy's product. */
export const blankRule = (product) => {
  const factKey = Object.keys(factsForProduct(product))[0] || "amount";
  return {
    id: nextId("r"),
    fact: factKey,
    operator: "gt",
    value: FACTS[factKey]?.unit === "boolean" ? false : 0,
    outcome: "refer",
    message: "",
    enabled: true,
  };
};

/** A deep copy with fresh ids, so a duplicate never collides with its original. */
export const cloneRule = (rule) => ({ ...rule, id: nextId("r") });
export const clonePolicy = (policy, existing) => {
  const names = new Set(existing.map((item) => item.name));
  let name = `${policy.name} (copy)`.slice(0, 100);
  for (let n = 2; names.has(name); n += 1)
    name = `${policy.name} (copy ${n})`.slice(0, 100);
  return {
    ...policy,
    id: nextId("p"),
    name,
    rules: policy.rules.map(cloneRule),
  };
};

export const download = (filename, type, content) => {
  const url = URL.createObjectURL(new Blob([content], { type }));
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
};

export const ruleMatches = (rule, { query, outcome }) => {
  if (outcome !== "all" && rule.outcome !== outcome) return false;
  if (!query) return true;
  const text =
    `${describeCondition(rule)} ${rule.message || ""} ${FACTS[rule.fact]?.label || ""}`.toLowerCase();
  return text.includes(query.toLowerCase());
};

export const blankPolicy = () => ({
  id: nextId("p"),
  name: "New policy",
  product: "personal",
  enabled: true,
  rules: [],
});
