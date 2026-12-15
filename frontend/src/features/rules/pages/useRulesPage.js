import { useEffect, useMemo, useState } from "react";
import { factsForProduct, validatePolicies } from "@/domain/creditRules";
import { validateEligibilityRules } from "@/domain/productEligibility";
import { api } from "@/shared/api/client";
import { hasPermission } from "@/domain/roles";
import { useAuth } from "@/admin/auth";
import { useToast } from "@/shared/ui/workspace";
import { policiesToCsv } from "../lib/rulesDiff";
import { blankPolicy, blankRule, cloneRule, clonePolicy, download } from "../lib/policy";

export function useRulesPage() {
  const { user } = useAuth();
  const notify = useToast();
  const canEdit = hasPermission(user, "rules.manage");
  const [state, setState] = useState({ status: "loading" });
  const [policies, setPolicies] = useState([]);
  // Product eligibility rules (EligibilityRules.jsx): saved and published with the policies.
  const [eligibility, setEligibility] = useState([]);
  const [note, setNote] = useState("");
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(null);
  const [error, setError] = useState("");
  const [simulation, setSimulation] = useState(null);
  const [publishOpen, setPublishOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [outcome, setOutcome] = useState("all");
  const [collapsed, setCollapsed] = useState(() => new Set());
  const [confirm, setConfirm] = useState(null);
  const [viewing, setViewing] = useState(null);

  const load = async () => {
    try {
      const data = await api("/rules");
      setState({ status: "ready", ...data });
      setPolicies((data.draft || data.published).policies);
      setEligibility((data.draft || data.published).eligibility || []);
      setNote(data.draft?.note || "");
      setDirty(false);
      setSimulation(null);
    } catch (loadError) {
      setState({ status: "error", message: loadError.message });
    }
  };

  useEffect(() => {
    load();
  }, []);

  // Warn before the tab closes with unsaved edits.
  useEffect(() => {
    if (!dirty) return undefined;
    const warn = (event) => {
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  const validation = useMemo(() => {
    try {
      validatePolicies(policies);
      validateEligibilityRules(eligibility);
      return null;
    } catch (validationError) {
      return validationError.message;
    }
  }, [policies, eligibility]);

  const changeEligibility = (rules) => {
    setEligibility(rules);
    setDirty(true);
  };

  const mutate = (updater) => {
    setPolicies(updater);
    setDirty(true);
    setSimulation(null);
  };
  const updatePolicy = (pi, changes) =>
    mutate((current) =>
      current.map((policy, index) =>
        index === pi ? { ...policy, ...changes } : policy,
      ),
    );
  const updateRule = (pi, ri, changes) =>
    mutate((current) =>
      current.map((policy, index) =>
        index === pi
          ? {
              ...policy,
              rules: policy.rules.map((rule, r) =>
                r === ri ? { ...rule, ...changes } : rule,
              ),
            }
          : policy,
      ),
    );
  const addRule = (pi) =>
    mutate((current) =>
      current.map((policy, index) =>
        index === pi
          ? { ...policy, rules: [...policy.rules, blankRule(policy.product)] }
          : policy,
      ),
    );
  const removeRule = (pi, ri) =>
    mutate((current) =>
      current.map((policy, index) =>
        index === pi
          ? { ...policy, rules: policy.rules.filter((_, r) => r !== ri) }
          : policy,
      ),
    );
  const duplicateRule = (pi, ri) =>
    mutate((current) =>
      current.map((policy, index) =>
        index === pi
          ? {
              ...policy,
              rules: policy.rules.flatMap((rule, r) =>
                r === ri ? [rule, cloneRule(rule)] : [rule],
              ),
            }
          : policy,
      ),
    );
  const duplicatePolicy = (pi) =>
    mutate((current) =>
      current.flatMap((policy, index) =>
        index === pi ? [policy, clonePolicy(policy, current)] : [policy],
      ),
    );
  const toggleCollapsed = (id) =>
    setCollapsed((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  const exportRules = (format) => {
    if (format === "json")
      download(
        "policy-rules.json",
        "application/json",
        JSON.stringify(policies, null, 2),
      );
    else download("policy-rules.csv", "text/csv", policiesToCsv(policies));
  };
  const addPolicy = () => mutate((current) => [...current, blankPolicy()]);
  const removePolicy = (pi) =>
    mutate((current) => current.filter((_, index) => index !== pi));

  // Changing a policy's product resets any rule whose fact no longer applies to it.
  const changeProduct = (pi, product) =>
    mutate((current) =>
      current.map((policy, index) => {
        if (index !== pi) return policy;
        const allowed = factsForProduct(product);
        const rules = policy.rules.map((rule) =>
          allowed[rule.fact]
            ? rule
            : {
                ...blankRule(product),
                id: rule.id,
                message: rule.message,
                outcome: rule.outcome,
              },
        );
        return { ...policy, product, rules };
      }),
    );

  const run = async (key, fn) => {
    setBusy(key);
    setError("");
    try {
      await fn();
    } catch (runError) {
      setError(runError.message);
    } finally {
      setBusy(null);
    }
  };

  const saveDraft = () =>
    run("save", async () => {
      await api("/rules/draft", {
        method: "PUT",
        body: { policies, eligibility, note },
      });
      notify("Draft saved");
      await load();
    });
  const simulate = () =>
    run("simulate", async () => {
      setSimulation(
        await api("/rules/simulate", { method: "POST", body: { policies } }),
      );
    });
  const discard = () =>
    run("discard", async () => {
      await api("/rules/draft", { method: "DELETE" });
      notify("Draft discarded");
      await load();
    });
  const restore = (version) =>
    run("restore", async () => {
      await api("/rules/restore", { method: "POST", body: { version } });
      notify(`Version ${version} restored as a draft`);
      await load();
    });
  const openVersion = (version) =>
    run("view", async () => {
      const { versions } = await api("/rules/versions");
      const found = versions.find((item) => item.version === version);
      if (found) setViewing(found);
    });
  const publish = () =>
    run("publish", async () => {
      if (dirty)
        await api("/rules/draft", {
          method: "PUT",
          body: { policies, eligibility, note },
        });
      const { published } = await api("/rules/publish", {
        method: "POST",
        body: { note },
      });
      setPublishOpen(false);
      notify(`Version ${published.version} is now in force`);
      await load();
    });


  return {
    canEdit, state, setState, policies, eligibility, note, setNote, dirty, busy, error, simulation,
    publishOpen, setPublishOpen, query, setQuery, outcome, setOutcome, collapsed, confirm, setConfirm,
    viewing, setViewing, load, validation, changeEligibility, updatePolicy, updateRule, addRule,
    removeRule, duplicateRule, duplicatePolicy, toggleCollapsed, exportRules, addPolicy, removePolicy,
    changeProduct, saveDraft, simulate, discard, restore, openVersion, publish,
  };
}
