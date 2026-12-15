import { useEffect, useMemo, useState } from "react";
import { factsForProduct, validatePolicies } from "@/domain/creditRules";
import { validateEligibilityRules } from "@/domain/productEligibility";
import { hasPermission } from "@/domain/roles";
import { useAuth } from '@/features/auth';
import { useToast } from "@/shared/ui/workspace";
import { policiesToCsv } from "../lib/rulesDiff";
import { useDiscardDraft, useFetchVersions, usePublish, useRestoreVersion, useRulesQuery, useSaveDraft, useSimulate } from "../api";
import { blankPolicy, blankRule, cloneRule, clonePolicy, download } from "../lib/policy";

export function useRulesPage() {
  const { user } = useAuth();
  const notify = useToast();
  const canEdit = hasPermission(user, "rules.manage");
  const policyQuery = useRulesQuery();
  // The policy as loaded: copied from the query once, when it first arrives, and read again only after
  // this page's own save, discard, restore or publish. A background refetch never replaces it, so
  // unsaved edits stay.
  const [loaded, setLoaded] = useState(null);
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

  const seed = (data) => {
    setLoaded(data);
    setPolicies((data.draft || data.published).policies);
    setEligibility((data.draft || data.published).eligibility || []);
    setNote(data.draft?.note || "");
    setDirty(false);
    setSimulation(null);
  };

  // The first read made since this page mounted and not failed: copy it in, once. A copy cached from an
  // earlier visit is never used, so a failed reopen shows the error rather than an older policy.
  if (!loaded && policyQuery.data && policyQuery.isFetchedAfterMount && !policyQuery.isError && !policyQuery.isFetching) seed(policyQuery.data);

  const state = loaded
    ? { status: "ready", ...loaded }
    : policyQuery.isError && !policyQuery.isFetching
      ? { status: "error", message: policyQuery.error.message }
      : { status: "loading" };

  const retry = () => {
    policyQuery.refetch();
  };

  const load = async () => {
    const { data } = await policyQuery.refetch({ throwOnError: true });
    seed(data);
  };

  const saveDraftMutation = useSaveDraft();
  const simulateMutation = useSimulate();
  const discardMutation = useDiscardDraft();
  const restoreMutation = useRestoreVersion();
  const publishMutation = usePublish();
  const fetchVersions = useFetchVersions();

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
      await saveDraftMutation.mutateAsync({ policies, eligibility, note });
      notify("Draft saved");
      await load();
    });
  const simulate = () =>
    run("simulate", async () => {
      setSimulation(
        await simulateMutation.mutateAsync({ policies }),
      );
    });
  const discard = () =>
    run("discard", async () => {
      await discardMutation.mutateAsync();
      notify("Draft discarded");
      await load();
    });
  const restore = (version) =>
    run("restore", async () => {
      await restoreMutation.mutateAsync(version);
      notify(`Version ${version} restored as a draft`);
      await load();
    });
  const openVersion = (version) =>
    run("view", async () => {
      const { versions } = await fetchVersions();
      const found = versions.find((item) => item.version === version);
      if (found) setViewing(found);
    });
  const publish = () =>
    run("publish", async () => {
      const { published } = await publishMutation.mutateAsync({
        save: dirty,
        policies,
        eligibility,
        note,
      });
      setPublishOpen(false);
      notify(`Version ${published.version} is now in force`);
      await load();
    });


  return {
    canEdit, state, retry, policies, eligibility, note, setNote, dirty, busy, error, simulation,
    publishOpen, setPublishOpen, query, setQuery, outcome, setOutcome, collapsed, confirm, setConfirm,
    viewing, setViewing, validation, changeEligibility, updatePolicy, updateRule, addRule,
    removeRule, duplicateRule, duplicatePolicy, toggleCollapsed, exportRules, addPolicy, removePolicy,
    changeProduct, saveDraft, simulate, discard, restore, openVersion, publish,
  };
}
