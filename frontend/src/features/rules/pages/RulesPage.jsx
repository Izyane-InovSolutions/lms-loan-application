import React from "react";
import { Link } from "react-router-dom";
import { Download, Eye, FlaskConical, FolderPlus, Loader2, RotateCcw, Rocket, Save, Search, Undo2 } from "lucide-react";
import { Button } from "@/shared/ui/button";
import { Input } from "@/shared/ui/input";
import { Select } from "@/shared/ui/select";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/shared/ui/dialog";
import { cn } from "@/shared/lib/utils";
import { OUTCOMES } from "@/domain/creditRules";
import { ErrorState, FormError, PageHeader, Panel, SkeletonRows, dateTime } from "@/shared/ui/workspace";
import { diffPolicies } from "../lib/rulesDiff";
import { EligibilityRules } from "../components/EligibilityRules";
import { PolicyEditor } from "../components/PolicyEditor";
import { PolicyReadOnly } from "../components/PolicyReadOnly";
import { SimulationResult } from "../components/SimulationResult";
import { DIFF_TONE } from "../components/parts";
import { CONFIRM_TEXT, ruleMatches } from "../lib/policy";
import { useRulesPage } from "./useRulesPage";

export function RulesPage() {
  const {
    canEdit, state, setState, policies, eligibility, note, setNote, dirty, busy, error, simulation,
    publishOpen, setPublishOpen, query, setQuery, outcome, setOutcome, collapsed, confirm, setConfirm,
    viewing, setViewing, load, validation, changeEligibility, updatePolicy, updateRule, addRule,
    removeRule, duplicateRule, duplicatePolicy, toggleCollapsed, exportRules, addPolicy, removePolicy,
    changeProduct, saveDraft, simulate, discard, restore, openVersion, publish,
  } = useRulesPage();

  if (state.status === "loading") {
    return <SkeletonRows rows={6} />;
  }
  if (state.status === "error") {
    return (
      <ErrorState
        message={state.message}
        onRetry={() => {
          setState({ status: "loading" });
          load();
        }}
      />
    );
  }

  const editing = Boolean(state.draft) || dirty;
  const filtering = Boolean(query.trim()) || outcome !== "all";
  const filter = { query: query.trim(), outcome };
  const changes = diffPolicies(state.published.policies, policies);
  const askDiscard = () =>
    dirty ? setConfirm({ kind: "discard" }) : discard();

  return (
    <div className="space-y-6">
      <PageHeader
        title="Policy rules"
        description="The lender’s policy, grouped into policies and checked automatically on every application. Rules recommend; an officer decides unless automatic decline is on in Settings. Turn a policy or rule off with its switch to pause it without losing it, or use the delete icon to remove it for good."
        actions={
          canEdit ? (
            <>
              {editing ? (
                <Button
                  variant="ghost"
                  onClick={askDiscard}
                  disabled={Boolean(busy)}
                >
                  <Undo2 />
                  Discard draft
                </Button>
              ) : null}
              <Button
                variant="outline"
                onClick={() => exportRules("json")}
                disabled={Boolean(busy)}
              >
                <Download />
                JSON
              </Button>
              <Button
                variant="outline"
                onClick={() => exportRules("csv")}
                disabled={Boolean(busy)}
              >
                <Download />
                CSV
              </Button>
              <Button
                variant="outline"
                onClick={simulate}
                disabled={Boolean(busy) || Boolean(validation)}
              >
                {busy === "simulate" ? (
                  <Loader2 className="animate-spin" />
                ) : (
                  <FlaskConical />
                )}
                Try on recent applications
              </Button>
              <Button
                variant="outline"
                onClick={saveDraft}
                disabled={Boolean(busy) || !dirty || Boolean(validation)}
              >
                {busy === "save" ? (
                  <Loader2 className="animate-spin" />
                ) : (
                  <Save />
                )}
                Save draft
              </Button>
              <Button
                onClick={() => setPublishOpen(true)}
                disabled={Boolean(busy) || !editing || Boolean(validation)}
              >
                <Rocket />
                Publish
              </Button>
            </>
          ) : null
        }
      />

      <p className="text-sm text-muted-foreground">
        {state.draft || dirty ? (
          <span className="font-medium text-warning">
            Editing a draft. Version {state.published.version} stays in force
            until you publish.
          </span>
        ) : (
          <>
            In force: version {state.published.version}, published{" "}
            {dateTime(state.published.publishedAt)}.
          </>
        )}
        {state.published.note && !editing ? ` ${state.published.note}` : ""}
      </p>

      {error || (canEdit && validation && dirty) ? (
        <FormError message={error || validation} />
      ) : null}

      {simulation ? <SimulationResult simulation={simulation} /> : null}

      <div className="flex flex-wrap items-center gap-2">
        <div className="relative min-w-48 max-w-sm flex-1">
          <Search
            className="pointer-events-none absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-muted-foreground"
            aria-hidden="true"
          />
          <Input
            aria-label="Search rules"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Search rules"
            className="h-9 pl-8 text-sm"
          />
        </div>
        <Select
          aria-label="Filter by outcome"
          value={outcome}
          onChange={(event) => setOutcome(event.target.value)}
          className="h-9 w-44 text-sm"
        >
          <option value="all">All outcomes</option>
          {Object.entries(OUTCOMES).map(([key, entry]) => (
            <option key={key} value={key}>
              {entry.label}
            </option>
          ))}
        </Select>
        {filtering ? (
          <Button
            variant="ghost"
            size="sm"
            onClick={() => {
              setQuery("");
              setOutcome("all");
            }}
          >
            Clear filters
          </Button>
        ) : null}
      </div>

      <div className="space-y-4">
        {filtering &&
        !policies.some((policy) =>
          policy.rules.some((rule) => ruleMatches(rule, filter)),
        ) ? (
          <p className="text-sm text-muted-foreground">No rules match.</p>
        ) : null}
        {policies.map((policy, pi) =>
          filtering &&
          !policy.rules.some((rule) =>
            ruleMatches(rule, filter),
          ) ? null : canEdit ? (
            <PolicyEditor
              key={policy.id}
              policy={policy}
              products={state.products || []}
              filter={filtering ? filter : null}
              collapsed={!filtering && collapsed.has(policy.id)}
              onToggleCollapsed={() => toggleCollapsed(policy.id)}
              onDuplicate={() => duplicatePolicy(pi)}
              onDuplicateRule={(ri) => duplicateRule(pi, ri)}
              onChangeName={(name) => updatePolicy(pi, { name })}
              onChangeProduct={(product) => changeProduct(pi, product)}
              onToggle={(enabled) => updatePolicy(pi, { enabled })}
              onRemove={() => setConfirm({ kind: "policy", pi })}
              onRuleChange={(ri, changes) => updateRule(pi, ri, changes)}
              onRuleRemove={(ri) => setConfirm({ kind: "rule", pi, ri })}
              onAddRule={() => addRule(pi)}
            />
          ) : (
            <PolicyReadOnly
              key={policy.id}
              products={state.products || []}
              policy={
                filtering
                  ? {
                      ...policy,
                      rules: policy.rules.filter((rule) =>
                        ruleMatches(rule, filter),
                      ),
                    }
                  : policy
              }
            />
          ),
        )}
        {canEdit ? (
          <Button variant="outline" onClick={addPolicy}>
            <FolderPlus />
            Add a policy
          </Button>
        ) : null}
      </div>

      <EligibilityRules
        rules={eligibility}
        canEdit={canEdit}
        products={state.products || []}
        loanTypes={state.loanTypes || []}
        onChange={changeEligibility}
      />

      {state.history.length > 1 ? (
        <Panel title="Earlier versions">
          <ul className="space-y-2 text-sm">
            {state.history.map((version) => (
              <li
                key={version.version}
                className="flex flex-wrap items-baseline gap-x-3"
              >
                <span className="font-medium text-foreground">
                  Version {version.version}
                </span>
                <span className="text-muted-foreground">
                  {version.status === "published" ? "in force" : "retired"},{" "}
                  {version.policyCount} policies, {version.ruleCount} rules,
                  published {dateTime(version.publishedAt)}
                </span>
                {version.note ? (
                  <span className="text-muted-foreground">{version.note}</span>
                ) : null}
                <span className="ml-auto flex gap-1">
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => openVersion(version.version)}
                    disabled={Boolean(busy)}
                  >
                    <Eye />
                    View
                  </Button>
                  {canEdit ? (
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() =>
                        dirty
                          ? setConfirm({
                              kind: "restore",
                              version: version.version,
                            })
                          : restore(version.version)
                      }
                      disabled={Boolean(busy)}
                    >
                      <RotateCcw />
                      Restore as draft
                    </Button>
                  ) : null}
                </span>
              </li>
            ))}
          </ul>
          <p className="mt-3 text-xs text-muted-foreground">
            Each prescreen records the version it used. Changes are also in the{" "}
            <Link to="/admin/audit" className="text-primary hover:underline">
              audit log
            </Link>
            .
          </p>
        </Panel>
      ) : null}

      <Dialog
        open={Boolean(viewing)}
        onOpenChange={(open) => !open && setViewing(null)}
      >
        <DialogContent className="max-h-[85vh] max-w-3xl overflow-y-auto">
          <DialogHeader>
            <DialogTitle>Version {viewing?.version}</DialogTitle>
            <DialogDescription>
              {viewing?.status === "published" ? "In force" : "Retired"},
              published {viewing ? dateTime(viewing.publishedAt) : ""}.{" "}
              {viewing?.note || ""}
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-3">
            {viewing?.policies.map((policy) => (
              <PolicyReadOnly key={policy.id} policy={policy} products={state.products || []} />
            ))}
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setViewing(null)}>
              Close
            </Button>
            {canEdit ? (
              <Button
                onClick={() => {
                  const version = viewing.version;
                  setViewing(null);
                  if (dirty) setConfirm({ kind: "restore", version });
                  else restore(version);
                }}
              >
                <RotateCcw />
                Restore as draft
              </Button>
            ) : null}
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog
        open={Boolean(confirm)}
        onOpenChange={(open) => !open && setConfirm(null)}
      >
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{CONFIRM_TEXT[confirm?.kind]?.title}</DialogTitle>
            <DialogDescription>
              {CONFIRM_TEXT[confirm?.kind]?.body}
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setConfirm(null)}>
              Cancel
            </Button>
            <Button
              variant="destructive"
              onClick={() => {
                const action = confirm;
                setConfirm(null);
                if (action.kind === "rule") removeRule(action.pi, action.ri);
                else if (action.kind === "policy") removePolicy(action.pi);
                else if (action.kind === "discard") discard();
                else if (action.kind === "restore") restore(action.version);
              }}
            >
              {CONFIRM_TEXT[confirm?.kind]?.action}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={publishOpen} onOpenChange={setPublishOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>
              Publish version {state.published.version + 1}?
            </DialogTitle>
            <DialogDescription>
              New applications are checked against it straight away. Existing
              prescreens keep their version until someone runs them again.
            </DialogDescription>
          </DialogHeader>
          <div
            className="max-h-64 space-y-1 overflow-y-auto rounded-md border p-3 text-sm"
            aria-label="Changes from the version in force"
          >
            {changes.length === 0 ? (
              <p className="text-muted-foreground">
                No differences from version {state.published.version}.
              </p>
            ) : (
              changes.map((change, index) => (
                <div key={index}>
                  <span
                    className={cn(
                      "mr-2 text-xs font-semibold uppercase",
                      DIFF_TONE[change.kind],
                    )}
                  >
                    {change.kind}
                  </span>
                  <span className="text-foreground">{change.title}</span>
                  {change.scope === "rule" ? (
                    <span className="text-muted-foreground">
                      {" "}
                      in {change.policy}
                    </span>
                  ) : null}
                  {change.changes?.map((item) => (
                    <p
                      key={item.field}
                      className="ml-4 text-xs text-muted-foreground"
                    >
                      {item.field}: {item.from} to {item.to}
                    </p>
                  ))}
                </div>
              ))
            )}
          </div>
          <div className="space-y-2">
            <label htmlFor="publish-note" className="text-sm font-medium">
              What changed and why
            </label>
            <Input
              id="publish-note"
              value={note}
              onChange={(event) => setNote(event.target.value)}
              placeholder="e.g. Split personal and business into separate policies"
            />
          </div>
          {error ? <FormError message={error} /> : null}
          <DialogFooter>
            <Button variant="outline" onClick={() => setPublishOpen(false)}>
              Cancel
            </Button>
            <Button onClick={publish} disabled={busy === "publish"}>
              {busy === "publish" ? (
                <Loader2 className="animate-spin" />
              ) : (
                <Rocket />
              )}
              Publish
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

