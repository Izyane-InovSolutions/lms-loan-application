import React, { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import {
  AlertTriangle,
  Archive,
  BookOpen,
  Check,
  Combine,
  Database,
  DatabaseZap,
  FileText,
  Gauge,
  Handshake,
  IdCard,
  Landmark,
  Loader2,
  MessageSquare,
  Package,
  Palette,
  PlugZap,
  Rocket,
  Scale,
  ScanText,
  Send,
  ShieldCheck,
  Trash2,
  Undo2,
  Workflow,
} from "lucide-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { TabsList, TabsTrigger } from "@/components/ui/tabs";
import { cn } from "@/lib/utils";
import { SimpleText } from "@/lib/simpleText";
import { registeredRoles, roleLabel } from "@/config/roles";
import {
  AI_CONNECTIONS,
  AI_FIELDS,
  AI_MODEL_PROVIDERS,
  OCR_ENGINES,
  isServiceReady,
} from "@/config/aiProviders";
import { api } from "../api";
import { useAuth } from "../auth";
import {
  Field,
  FormError,
  PageHeader,
  Panel,
  dateTime,
  useToast,
} from "../components";
import { DocumentTemplatesTab } from "./DocumentTemplatesTab";
import { BrandingTab } from "./BrandingTab";
import { CrbTab } from "./CrbTab";
import { LoanPoliciesTab } from "./LoanPoliciesTab";
import { KycTab } from "./KycTab";
import { ProductsTab } from "./ProductsTab";
import { PartnersTab } from "./PartnersTab";
import { DangerZoneTab } from "./DangerZoneTab";
import { LedgerTab } from "./LedgerTab";
import { DataSourcesTab } from "./DataSourcesTab";

/*
 * The settings sections, in groups. On larger screens the groups are line tabs with the
 * selected group's sections as a second row of tabs below; on a phone they are one grouped
 * dropdown. Choosing a group opens its first section. `hint` is the line shown
 * under the section's name, so an admin knows they are in the right place.
 */
const TAB_GROUPS = [
  {
    label: "Lending",
    tabs: [
      { id: "workflow", label: "Credit workflow", icon: Workflow, hint: "Stages, approvals, offers and what applicants are offered." },
      { id: "products", label: "Loan products", icon: Package, hint: "The loans you offer, their pricing, documents and eligibility." },
      { id: "partners", label: "Partners", icon: Handshake, hint: "MoU partners and their staff lists." },
      // Shown only where the server has these rules (GET /settings/loanPurposes).
      { id: "buyouts", label: "Buyouts and clearance", icon: Combine, hint: "Loans that settle other loans, clearance letters, and who approves the rules for them.", loanPolicies: true },
    ],
  },
  {
    label: "Checks",
    tabs: [
      { id: "kyc", label: "Customer records", icon: IdCard, hint: "Your KYC platform, to look up applicants and fill in their forms." },
      { id: "crb", label: "Credit bureau", icon: Gauge, hint: "Which bureau to use, when reports are pulled, and consent." },
      { id: "ai", label: "AI", icon: ScanText, hint: "AI document checks and AI insights on applications." },
      { id: "zra", label: "ZRA Web Services", icon: Landmark, hint: "Verifying NRCs, TPINs and passports with ZRA." },
    ],
  },
  {
    label: "Connections",
    tabs: [
      { id: "lms", label: "LMS connection", icon: PlugZap, hint: "Handing approved applications to the loan management system." },
      { id: "ledger", label: "Ledger connections", icon: BookOpen, hint: "Posting loan payouts, fees and insurance to your accounting ledgers." },
      { id: "dataSources", label: "Data sources", icon: DatabaseZap, hint: "Where loan products, collateral types and collateral items come from." },
      { id: "notifications", label: "Notifications and SMS", icon: MessageSquare, hint: "Emails and texts to applicants and staff." },
    ],
  },
  {
    label: "Brand and documents",
    tabs: [
      { id: "branding", label: "Branding", icon: Palette, hint: "Name, logo, letterhead contacts and theme." },
      { id: "documents", label: "Offer documents", icon: FileText, hint: "The templates offer letters and agreements are made from." },
      { id: "legal", label: "Terms and privacy", icon: Scale, hint: "The terms and privacy notice applicants agree to." },
    ],
  },
  {
    label: "Workspace",
    tabs: [
      { id: "security", label: "Security", icon: ShieldCheck, hint: "Sign-in, sessions and two-factor authentication." },
      // Shown only where the server switches the tool on (api/_lib/features.js).
      { id: "retention", label: "Data retention", icon: Archive, hint: "How long applications and documents are kept.", feature: "retentionSettings" },
      { id: "demo", label: "Sample data", icon: Database, hint: "Load or clear demonstration data.", demoOnly: true },
      { id: "danger", label: "Danger zone", icon: AlertTriangle, hint: "Actions that can't be undone.", adminOnly: true, feature: "dataWipe", danger: true },
    ],
  },
];

export function Toggle({ id, label, description, checked, onChange, disabled }) {
  return (
    <label
      htmlFor={id}
      className={cn(
        "flex cursor-pointer items-start justify-between gap-6",
        disabled && "cursor-not-allowed opacity-60",
      )}
    >
      <span>
        <span className="block text-sm font-medium text-foreground">
          {label}
        </span>
        {description ? (
          <span className="mt-0.5 block text-sm text-muted-foreground">
            {description}
          </span>
        ) : null}
      </span>
      <span className="relative mt-0.5 shrink-0">
        <input
          id={id}
          type="checkbox"
          role="switch"
          checked={checked}
          disabled={disabled}
          onChange={(event) => onChange(event.target.checked)}
          className="peer sr-only"
        />
        <span className="block h-6 w-11 rounded-full bg-muted transition-colors peer-checked:bg-primary peer-focus-visible:ring-2 peer-focus-visible:ring-ring peer-focus-visible:ring-offset-2" />
        <span className="absolute left-0.5 top-0.5 size-5 rounded-full bg-white shadow transition-transform peer-checked:translate-x-5" />
      </span>
    </label>
  );
}

export function SaveBar({ dirty, saving, onSave, children }) {
  return (
    <div className="mt-5 flex flex-wrap items-center justify-end gap-2 border-t pt-4">
      {children}
      <Button size="sm" onClick={onSave} disabled={!dirty || saving}>
        {saving ? <Loader2 className="animate-spin" /> : null}
        Save
      </Button>
    </div>
  );
}

/** One settings key: edited locally, saved whole, with the server's validation message on failure. */
export function useSettingGroup(key, initial, notify) {
  const [value, setValue] = useState(initial);
  const [saved, setSaved] = useState(initial);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    setValue(initial);
    setSaved(initial);
  }, [initial]);
  const save = async (override) => {
    setSaving(true);
    setError("");
    try {
      const response = await api(`/settings/${key}`, {
        method: "PUT",
        body: override || value,
      });
      setSaved(response[key]);
      setValue(response[key]);
      notify("Settings saved");
      return response[key];
    } catch (saveError) {
      setError(saveError.message);
      return null;
    } finally {
      setSaving(false);
    }
  };
  return {
    value,
    set: (changes) => setValue((prev) => ({ ...prev, ...changes })),
    dirty: JSON.stringify(value) !== JSON.stringify(saved),
    saving,
    error,
    save,
  };
}

export function SettingsPage() {
  const notify = useToast();
  const { demoEnabled, user, features } = useAuth();
  const [params, setParams] = useSearchParams();
  const [state, setState] = useState({ status: "loading" });
  const tab = params.get("tab") || "workflow";
  // The rules for buyouts and clearance letters; null on a server without them, and while they load.
  const [loanPolicies, setLoanPolicies] = useState(null);

  const load = useCallback(() => {
    api("/settings")
      .then((data) => setState({ status: "ready", ...data }))
      .catch((error) => setState({ status: "error", message: error.message }));
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  useEffect(() => {
    api("/settings/loanPurposes")
      .then(setLoanPolicies)
      .catch((error) => {
        if (![403, 404].includes(error.status)) notify(`The rules for buyouts couldn’t be loaded. ${error.message}`, { tone: "error" });
      });
  }, [notify]);

  const allowed = (entry) =>
    (!entry.loanPolicies || loanPolicies) &&
    (!entry.demoOnly || demoEnabled) &&
    (!entry.adminOnly || user?.role === "admin") &&
    (!entry.feature || features?.[entry.feature]);
  const groups = TAB_GROUPS.map((group) => ({ ...group, tabs: group.tabs.filter(allowed) })).filter((group) => group.tabs.length);
  const currentGroup = groups.find((group) => group.tabs.some((entry) => entry.id === tab));
  const current = currentGroup?.tabs.find((entry) => entry.id === tab);
  const legalNeedsAttention = Boolean(state.legalPlaceholders && (state.legalPlaceholders.terms || state.legalPlaceholders.privacy));
  const choose = (id) => setParams({ tab: id }, { replace: true });

  return (
    <div className="space-y-6">
      <PageHeader
        title="Settings"
        description="How the workspace runs. Every change is recorded in the audit log."
      />

      {/* Phones: every section in one grouped dropdown. */}
      <div className="md:hidden">
        <label htmlFor="settings-section" className="mb-1.5 block text-sm font-medium text-foreground">
          Section
        </label>
        <Select id="settings-section" value={tab} onChange={(event) => choose(event.target.value)}>
          {groups.map((group) => (
            <optgroup key={group.label} label={group.label}>
              {group.tabs.map((entry) => (
                <option key={entry.id} value={entry.id}>
                  {entry.label}
                  {entry.id === "legal" && legalNeedsAttention ? " (needs attention)" : ""}
                </option>
              ))}
            </optgroup>
          ))}
        </Select>
      </div>

      {/* Larger screens: the categories as line tabs, then only that category's sections. */}
      <nav aria-label="Settings sections" className="hidden space-y-4 md:block">
        <TabsList
          variant="line"
          aria-label="Settings categories"
          value={currentGroup?.label}
          onValueChange={(label) => {
            const group = groups.find((entry) => entry.label === label);
            if (group && group !== currentGroup) choose(group.tabs[0].id);
          }}
        >
          {groups.map((group) => (
            <TabsTrigger key={group.label} value={group.label}>
              {group.label}
              {group.tabs.some((entry) => entry.id === "legal") && legalNeedsAttention ? (
                <span className="inline-block size-1.5 rounded-full bg-warning" aria-label="needs attention" />
              ) : null}
            </TabsTrigger>
          ))}
        </TabsList>

        {currentGroup && currentGroup.tabs.length > 1 ? (
          <TabsList aria-label={currentGroup.label} value={tab} onValueChange={choose}>
            {currentGroup.tabs.map((entry) => {
              const Icon = entry.icon;
              return (
                <TabsTrigger key={entry.id} value={entry.id} title={entry.hint} tone={entry.danger ? "danger" : undefined}>
                  <Icon aria-hidden="true" />
                  {entry.label}
                  {entry.id === "legal" && legalNeedsAttention ? (
                    <span className="inline-block size-1.5 rounded-full bg-warning" aria-label="needs attention" />
                  ) : null}
                </TabsTrigger>
              );
            })}
          </TabsList>
        ) : null}
      </nav>

      {current ? (
        <div className="flex items-start gap-3">
          <span className={cn("grid size-9 shrink-0 place-items-center rounded-md", current.danger ? "bg-destructive/10 text-destructive" : "bg-primary/10 text-primary")}>
            <current.icon className="size-4" aria-hidden="true" />
          </span>
          <div>
            <h2 className="text-lg font-semibold leading-tight text-foreground">{current.label}</h2>
            <p className="text-sm text-muted-foreground">{current.hint}</p>
          </div>
        </div>
      ) : null}

      {state.status === "loading" ? (
        <p className="flex items-center gap-2 text-sm text-muted-foreground">
          <Loader2 className="size-4 animate-spin" aria-hidden="true" />
          Loading settings…
        </p>
      ) : state.status === "error" ? (
        <FormError message={state.message} />
      ) : (
        <>
          {tab === "workflow" ? (
            <WorkflowTab settings={state.settings} notify={notify} />
          ) : null}
          {tab === "products" ? (
            <ProductsTab settings={state.settings} notify={notify} />
          ) : null}
          {tab === "partners" ? (
            <PartnersTab settings={state.settings} notify={notify} onSaved={load} />
          ) : null}
          {tab === "buyouts" && loanPolicies ? (
            <LoanPoliciesTab initial={loanPolicies} notify={notify} />
          ) : null}
          {tab === "lms" ? (
            <LmsTab
              settings={state.settings}
              integrations={state.integrations}
              notify={notify}
              onSaved={load}
            />
          ) : null}
          {tab === "ledger" ? <LedgerTab notify={notify} /> : null}
          {tab === "dataSources" ? <DataSourcesTab notify={notify} /> : null}
          {tab === "zra" ? (
            <ZraTab
              settings={state.settings}
              integrations={state.integrations}
              notify={notify}
              onSaved={load}
            />
          ) : null}
          {tab === "kyc" ? (
            <KycTab settings={state.settings} notify={notify} />
          ) : null}
          {tab === "crb" ? (
            <CrbTab
              settings={state.settings}
              integrations={state.integrations}
              notify={notify}
              onSaved={load}
            />
          ) : null}
          {tab === "notifications" ? (
            <NotificationsTab
              settings={state.settings}
              integrations={state.integrations}
              notify={notify}
            />
          ) : null}
          {tab === "ai" ? (
            <AiTab
              settings={state.settings}
              integrations={state.integrations}
              notify={notify}
              onSaved={load}
            />
          ) : null}
          {tab === "retention" && features?.retentionSettings ? (
            <RetentionTab initial={state.settings.retention} notify={notify} />
          ) : null}
          {tab === "security" ? (
            <SecurityTab initial={state.settings.security} notify={notify} />
          ) : null}
          {tab === "branding" ? (
            <BrandingTab initial={state.settings.branding} notify={notify} />
          ) : null}
          {tab === "documents" ? (
            <DocumentTemplatesTab notify={notify} />
          ) : null}
          {tab === "legal" ? (
            <LegalTab notify={notify} onPublished={load} />
          ) : null}
          {tab === "demo" && demoEnabled ? (
            <SampleData notify={notify} />
          ) : null}
          {tab === "danger" && user?.role === "admin" && features?.dataWipe ? (
            <DangerZoneTab notify={notify} />
          ) : null}
        </>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------

/** Where a setting went: the Workflow editor, which owns the flow now. */
function WorkflowPointer({ children }) {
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

function WorkflowTab({ settings, notify }) {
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

// ---------------------------------------------------------------------------

function LmsTab({ settings, integrations, notify, onSaved }) {
  const connection = useSettingGroup(
    "lmsConnection",
    settings.lmsConnection,
    notify,
  );
  const timing = useSettingGroup("lms", settings.lms, notify);
  const [test, setTest] = useState(null);
  const [testing, setTesting] = useState(false);
  const value = connection.value;
  const setMethod = (key, path) =>
    connection.set({ methods: { ...value.methods, [key]: path } });

  const runTest = async () => {
    setTesting(true);
    setTest(null);
    try {
      setTest(
        await api("/settings/lms/test", {
          method: "POST",
          body: { ...value, disbursedStatuses: value.disbursedStatuses },
        }),
      );
    } catch (error) {
      setTest({ ok: false, message: error.message });
    } finally {
      setTesting(false);
    }
  };

  const envNote =
    integrations.lms.source === "environment"
      ? "Currently connected through environment variables. Switch this on to manage the connection here instead."
      : integrations.lms.connected
        ? "Connected."
        : "Not connected. The workspace runs on its own: applications are appraised and decided here, and nothing is sent anywhere.";

  return (
    <div className="space-y-6">
      <Panel title="Connection" description={envNote}>
        <div className="space-y-5">
          <Toggle
            id="lms-enabled"
            label="Connect to the LMS"
            description="Frappe LMS. Enter the details the LMS team provides."
            checked={value.enabled}
            onChange={(enabled) => connection.set({ enabled })}
          />
          <Toggle
            id="lms-security"
            label="Send collateral and guarantors as lists"
            description="Adds collateral_items (each item with its valuation, haircut, loan-to-value and lending value) and guarantors to each loan sent. Turn on only once the LMS team’s method accepts them; the one-line collateral_pledged is always sent."
            checked={Boolean(value.sendSecurity)}
            onChange={(sendSecurity) => connection.set({ sendSecurity })}
          />
          <Field
            id="lms-url"
            label="LMS address"
            hint="For example https://api.erp.lms.example.com"
          >
            <Input
              id="lms-url"
              value={value.baseUrl}
              onChange={(event) =>
                connection.set({ baseUrl: event.target.value })
              }
              placeholder="https://"
            />
          </Field>
          <fieldset className="space-y-2">
            <legend className="text-sm font-medium text-foreground">
              Sign in with
            </legend>
            <div className="grid gap-2 sm:grid-cols-2">
              {[
                [
                  "token",
                  "API key and secret",
                  "Recommended: a Frappe integration user with only the permissions it needs.",
                ],
                [
                  "password",
                  "Username and password",
                  "The LMS login method. Use while an API key is not available.",
                ],
              ].map(([method, label, hint]) => (
                <label
                  key={method}
                  className={cn(
                    "flex cursor-pointer items-start gap-3 rounded-lg border p-3",
                    value.authMethod === method &&
                      "border-primary bg-primary/5",
                  )}
                >
                  <input
                    type="radio"
                    name="lms-auth"
                    checked={value.authMethod === method}
                    onChange={() => connection.set({ authMethod: method })}
                    className="mt-1 accent-[hsl(var(--primary))]"
                  />
                  <span>
                    <span className="block text-sm font-medium text-foreground">
                      {label}
                    </span>
                    <span className="block text-xs text-muted-foreground">
                      {hint}
                    </span>
                  </span>
                </label>
              ))}
            </div>
          </fieldset>
          {value.authMethod === "token" ? (
            <div className="grid gap-4 sm:grid-cols-2">
              <Field id="lms-key" label="API key">
                <Input
                  id="lms-key"
                  autoComplete="off"
                  value={value.apiKey}
                  onChange={(event) =>
                    connection.set({ apiKey: event.target.value })
                  }
                />
              </Field>
              <SecretField
                id="lms-secret"
                label="API secret"
                isSet={value.apiSecretSet}
                value={value.apiSecret}
                onChange={(apiSecret) => connection.set({ apiSecret })}
              />
            </div>
          ) : (
            <div className="grid gap-4 sm:grid-cols-2">
              <Field id="lms-user" label="Username">
                <Input
                  id="lms-user"
                  autoComplete="off"
                  value={value.username}
                  onChange={(event) =>
                    connection.set({ username: event.target.value })
                  }
                />
              </Field>
              <SecretField
                id="lms-password"
                label="Password"
                isSet={value.passwordSet}
                value={value.password}
                onChange={(password) => connection.set({ password })}
              />
            </div>
          )}
          <details className="rounded-lg border p-4">
            <summary className="cursor-pointer text-sm font-medium text-foreground">
              Advanced: method names and fields
            </summary>
            <p className="mt-2 text-xs text-muted-foreground">
              Change these only if the LMS team names their methods or fields
              differently.
            </p>
            <div className="mt-4 space-y-4">
              {[
                ["create", "Create application method"],
                ["upload", "Upload file method"],
                ["byEmail", "Find applications by email method"],
                ["login", "Login method (username and password only)"],
              ].map(([key, label]) => (
                <Field key={key} id={`lms-method-${key}`} label={label}>
                  <Input
                    id={`lms-method-${key}`}
                    value={value.methods[key]}
                    onChange={(event) => setMethod(key, event.target.value)}
                    className="font-mono text-xs"
                  />
                </Field>
              ))}
              <div className="grid gap-4 sm:grid-cols-2">
                <Field
                  id="lms-ref"
                  label="Field for our reference"
                  hint="Lets the LMS spot a resend. Leave empty if the doctype has no such field."
                >
                  <Input
                    id="lms-ref"
                    value={value.referenceField}
                    onChange={(event) =>
                      connection.set({ referenceField: event.target.value })
                    }
                    className="font-mono text-xs"
                  />
                </Field>
                <Field id="lms-timeout" label="Timeout (seconds)">
                  <Input
                    id="lms-timeout"
                    type="number"
                    min="5"
                    max="300"
                    value={value.timeoutSeconds}
                    onChange={(event) =>
                      connection.set({ timeoutSeconds: event.target.value })
                    }
                  />
                </Field>
                <Field id="lms-status" label="Status field">
                  <Input
                    id="lms-status"
                    value={value.statusField}
                    onChange={(event) =>
                      connection.set({ statusField: event.target.value })
                    }
                    className="font-mono text-xs"
                  />
                </Field>
                <Field
                  id="lms-paid"
                  label="Statuses that mean paid out"
                  hint="Comma-separated. Those loans are marked paid out here."
                >
                  <Input
                    id="lms-paid"
                    value={
                      Array.isArray(value.disbursedStatuses)
                        ? value.disbursedStatuses.join(", ")
                        : value.disbursedStatuses
                    }
                    onChange={(event) =>
                      connection.set({
                        disbursedStatuses: event.target.value
                          .split(",")
                          .map((entry) => entry.trim()),
                      })
                    }
                  />
                </Field>
              </div>
            </div>
          </details>
          {test ? (
            <p
              role="status"
              className={cn(
                "flex items-start gap-2 rounded-md p-3 text-sm",
                test.ok
                  ? "bg-success/10 text-success"
                  : "bg-destructive/10 text-destructive",
              )}
            >
              {test.ok ? (
                <Check className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
              ) : (
                <AlertTriangle
                  className="mt-0.5 size-4 shrink-0"
                  aria-hidden="true"
                />
              )}
              {test.message}
            </p>
          ) : null}
        </div>
        <FormError message={connection.error} />
        <SaveBar
          dirty={connection.dirty}
          saving={connection.saving}
          onSave={async () => (await connection.save()) && onSaved()}
        >
          <Button
            variant="outline"
            size="sm"
            onClick={runTest}
            disabled={testing || !value.baseUrl}
          >
            {testing ? <Loader2 className="animate-spin" /> : <PlugZap />}
            Test connection
          </Button>
        </SaveBar>
      </Panel>

      <Panel title="When to hand over">
        <WorkflowPointer>
          Which state hands a loan to the LMS is set on that state in the
        </WorkflowPointer>
        <div className="mt-4">
          <Toggle
            id="send-prescreen"
            label="Include the prescreen"
            description="Adds the credit rules result and AI review as ai_prescreening. Needs that field on the Frappe doctype."
            checked={timing.value.sendPrescreen}
            onChange={(sendPrescreen) => timing.set({ sendPrescreen })}
          />
        </div>
        <FormError message={timing.error} />
        <SaveBar
          dirty={timing.dirty}
          saving={timing.saving}
          onSave={() => timing.save()}
        />
      </Panel>
    </div>
  );
}

function ZraTab({ settings, integrations, notify, onSaved }) {
  const connection = useSettingGroup("zra", settings.zra, notify);
  const [test, setTest] = useState(null);
  const [testing, setTesting] = useState(false);
  const value = connection.value;
  const sourceNote =
    integrations.zra.source === "database"
      ? "Using the encrypted connection saved in this database."
      : integrations.zra.configured
        ? "Using the server environment connection. Enable and save this form to switch to database settings."
        : "No complete connection is configured yet. Save one here or set server environment variables.";

  const runTest = async () => {
    setTesting(true);
    setTest(null);
    try {
      const body = value.enabled || value.baseUrl ? value : {};
      setTest(await api("/settings/zra/test", { method: "POST", body }));
    } catch (error) {
      setTest({ ok: false, message: error.message });
    } finally {
      setTesting(false);
    }
  };

  return (
    <div>
      <Panel title="ZRA Web Services" description={sourceNote}>
        <div className="space-y-5">
          <Toggle
            id="zra-enabled"
            label="Use database connection settings"
            description="When enabled, this encrypted database connection takes precedence over server environment variables."
            checked={value.enabled}
            onChange={(enabled) => connection.set({ enabled })}
          />
          <Field
            id="zra-base-url"
            label="ZRA HTTPS origin"
            hint="Use the approved HTTPS origin reachable through your ZRA VPN. Do not include an API path."
          >
            <Input
              id="zra-base-url"
              value={value.baseUrl}
              onChange={(event) =>
                connection.set({ baseUrl: event.target.value })
              }
              placeholder="https://zws.zra.org.zm"
            />
          </Field>
          <div className="grid gap-4 sm:grid-cols-2">
            <SecretField
              id="zra-api-key"
              label="ZRA API key"
              isSet={value.apiKeySet}
              value={value.apiKey}
              onChange={(apiKey) => connection.set({ apiKey })}
            />
            <SecretField
              id="zra-username"
              label="ZRA username"
              isSet={value.usernameSet}
              value={value.username}
              onChange={(username) => connection.set({ username })}
            />
            <SecretField
              id="zra-password"
              label="ZRA password"
              isSet={value.passwordSet}
              value={value.password}
              onChange={(password) => connection.set({ password })}
            />
            <Field id="zra-timeout" label="Request timeout (seconds)">
              <Input
                id="zra-timeout"
                type="number"
                min="5"
                max="120"
                value={value.timeoutSeconds}
                onChange={(event) =>
                  connection.set({ timeoutSeconds: event.target.value })
                }
              />
            </Field>
          </div>
          {test ? (
            <p
              role="status"
              className={cn(
                "flex items-start gap-2 rounded-md p-3 text-sm",
                test.ok
                  ? "bg-success/10 text-success"
                  : "bg-destructive/10 text-destructive",
              )}
            >
              {test.ok ? (
                <Check className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
              ) : (
                <AlertTriangle
                  className="mt-0.5 size-4 shrink-0"
                  aria-hidden="true"
                />
              )}
              {test.message}
            </p>
          ) : null}
        </div>
        <FormError message={connection.error} />
        <SaveBar
          dirty={connection.dirty}
          saving={connection.saving}
          onSave={async () => (await connection.save()) && onSaved()}
        >
          <Button
            variant="outline"
            size="sm"
            onClick={runTest}
            disabled={testing}
          >
            {testing ? <Loader2 className="animate-spin" /> : <PlugZap />}
            Test ZRA login
          </Button>
        </SaveBar>
      </Panel>
    </div>
  );
}

/** A credential input: never shows the stored value; blank keeps it. */
export function SecretField({
  id,
  label,
  isSet,
  value,
  onChange,
  unsetHint = "Stored encrypted.",
}) {
  return (
    <Field
      id={id}
      label={label}
      hint={
        isSet ? "Saved. Leave blank to keep it, or type a new one." : unsetHint
      }
    >
      <Input
        id={id}
        type="password"
        autoComplete="new-password"
        placeholder={isSet ? "••••••••" : ""}
        value={value || ""}
        onChange={(event) => onChange(event.target.value)}
      />
    </Field>
  );
}

// ---------------------------------------------------------------------------

function NotificationsTab({ settings, integrations, notify }) {
  const prefs = useSettingGroup(
    "notifications",
    settings.notifications,
    notify,
  );
  const sms = useSettingGroup("sms", settings.sms, notify);
  const [phone, setPhone] = useState("");
  const [test, setTest] = useState(null);

  const sendTest = async () => {
    setTest(null);
    try {
      setTest(
        await api("/settings/sms/test", { method: "POST", body: { phone } }),
      );
    } catch (error) {
      setTest({ ok: false, message: error.message });
    }
  };

  return (
    <div className="space-y-6">
      <Panel
        title="Who hears about what"
        description={
          integrations.email
            ? "Email is set up."
            : "Email isn’t set up (EMAIL_* variables), so only in-app notifications work."
        }
      >
        <div className="space-y-5">
          <Toggle
            id="staff-email"
            label="Email staff their notifications"
            description="New applications, cases assigned to them, customer replies, decisions waiting, and a daily overdue reminder. Each person can turn their emails off."
            checked={prefs.value.staffEmail}
            onChange={(staffEmail) => prefs.set({ staffEmail })}
          />
          <Toggle
            id="customer-sms"
            label="Text customers"
            description="When we need something from them, and when a decision is made. Needs an SMS provider."
            checked={prefs.value.customerSms}
            onChange={(customerSms) => prefs.set({ customerSms })}
          />
        </div>
        <FormError message={prefs.error} />
        <SaveBar
          dirty={prefs.dirty}
          saving={prefs.saving}
          onSave={() => prefs.save()}
        />
      </Panel>
      <Panel title="SMS provider">
        <div className="space-y-5">
          <Field id="sms-provider" label="Provider">
            <Select
              id="sms-provider"
              value={sms.value.provider}
              onChange={(event) => sms.set({ provider: event.target.value })}
            >
              <option value="none">None</option>
              <option value="africastalking">Africa’s Talking</option>
            </Select>
          </Field>
          {sms.value.provider === "africastalking" ? (
            <>
              <div className="grid gap-4 sm:grid-cols-2">
                <Field
                  id="sms-username"
                  label="Username"
                  hint="“sandbox” for their test environment."
                >
                  <Input
                    id="sms-username"
                    value={sms.value.username}
                    onChange={(event) =>
                      sms.set({ username: event.target.value })
                    }
                  />
                </Field>
                <SecretField
                  id="sms-key"
                  label="API key"
                  isSet={sms.value.apiKeySet}
                  value={sms.value.apiKey}
                  onChange={(apiKey) => sms.set({ apiKey })}
                />
              </div>
              <Field
                id="sms-sender"
                label="Sender ID (optional)"
                hint="Up to 11 characters, as registered with the provider."
              >
                <Input
                  id="sms-sender"
                  maxLength={11}
                  value={sms.value.senderId}
                  onChange={(event) =>
                    sms.set({ senderId: event.target.value })
                  }
                />
              </Field>
              <div className="flex gap-2">
                <Input
                  aria-label="Phone number for a test"
                  placeholder="0971234567"
                  value={phone}
                  onChange={(event) => setPhone(event.target.value)}
                />
                <Button
                  variant="outline"
                  onClick={sendTest}
                  disabled={!phone || sms.dirty}
                >
                  <Send />
                  Send test
                </Button>
              </div>
              {test ? (
                <p
                  className={cn(
                    "text-sm",
                    test.ok ? "text-success" : "text-destructive",
                  )}
                >
                  {test.message}
                </p>
              ) : null}
            </>
          ) : null}
        </div>
        <FormError message={sms.error} />
        <SaveBar
          dirty={sms.dirty}
          saving={sms.saving}
          onSave={() => sms.save()}
        />
      </Panel>
    </div>
  );
}

// ---------------------------------------------------------------------------

const AI_SERVICES = [...AI_MODEL_PROVIDERS, ...OCR_ENGINES];
const connectionLabel = (service) =>
  AI_CONNECTIONS.find((connection) => connection.id === service.connection)
    .label;

function TestResult({ result }) {
  return (
    <p
      role="status"
      className={cn(
        "flex items-start gap-2 rounded-md p-3 text-sm",
        result.ok
          ? "bg-success/10 text-success"
          : "bg-destructive/10 text-destructive",
      )}
    >
      {result.ok ? (
        <Check className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
      ) : (
        <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
      )}
      <span className="break-words">{result.message}</span>
    </p>
  );
}

/** One connection field from src/config/aiProviders.js. */
function AiFieldInput({ field, value, fromEnv, onChange }) {
  const id = `ai-${field.key}`;
  const envHint = fromEnv
    ? `Using ${field.env} from the environment. Type a value to replace it here.`
    : null;
  if (field.kind === "json") {
    return (
      <div className="sm:col-span-2">
        <Field
          id={id}
          label={field.label}
          hint={
            value[`${field.key}Set`]
              ? "Saved. Leave blank to keep it, or paste a new one."
              : envHint || "Paste the whole JSON key file. Stored encrypted."
          }
        >
          <textarea
            id={id}
            rows={4}
            spellCheck={false}
            autoComplete="off"
            placeholder={
              value[`${field.key}Set`]
                ? "••••••••"
                : '{ "type": "service_account", … }'
            }
            value={value[field.key] || ""}
            onChange={(event) => onChange(event.target.value)}
            className="w-full rounded-md border border-input bg-background px-3 py-2 font-mono text-xs focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          />
        </Field>
      </div>
    );
  }
  if (field.secret) {
    return (
      <SecretField
        id={id}
        label={field.label}
        isSet={value[`${field.key}Set`]}
        value={value[field.key]}
        onChange={onChange}
        unsetHint={envHint || "Stored encrypted."}
      />
    );
  }
  const hint = [
    field.hint,
    fromEnv
      ? `Blank uses ${field.env} from the environment.`
      : field.default
        ? `Blank uses ${field.default}.`
        : null,
  ]
    .filter(Boolean)
    .join(" ");
  return (
    <Field id={id} label={field.label} hint={hint || undefined}>
      <Input
        id={id}
        value={value[field.key] || ""}
        placeholder={field.placeholder || field.default || ""}
        onChange={(event) => onChange(event.target.value)}
      />
    </Field>
  );
}

function AiTab({ settings, integrations, notify, onSaved }) {
  const ai = useSettingGroup("ai", settings.ai, notify);
  const [tests, setTests] = useState({});
  const { active, fallbacks, ocr, environment } = integrations.ai;
  const value = ai.value;
  const envSet = useMemo(() => new Set(environment.set), [environment.set]);
  const has = (key) =>
    Boolean(
      value[key] ||
      value[`${key}Set`] ||
      envSet.has(key) ||
      AI_FIELDS.find((field) => field.key === key)?.default,
    );
  const ready = (service) => isServiceReady(service, has);
  const chosenId =
    value.provider === "environment" ? environment.provider : value.provider;
  const chosen = AI_MODEL_PROVIDERS.find((entry) => entry.id === chosenId);
  const ocrEngine = OCR_ENGINES.find((entry) => entry.id === value.ocr);

  // Connections in use when the page loaded start open; the rest stay folded.
  const inUse = useMemo(() => {
    const saved = settings.ai;
    const savedChoice =
      saved.provider === "environment" ? environment.provider : saved.provider;
    const ids = [
      savedChoice,
      ...(saved.fallback ? saved.fallbacks : []),
      saved.ocr,
    ];
    return new Set(
      AI_SERVICES.filter((service) => ids.includes(service.id)).map(
        (service) => service.connection,
      ),
    );
  }, [settings.ai, environment.provider]);

  const runTest = async (service) => {
    setTests((prev) => ({ ...prev, [service.id]: { pending: true } }));
    const connection = AI_CONNECTIONS.find(
      (entry) => entry.id === service.connection,
    );
    const values = Object.fromEntries(
      connection.fields
        .filter((field) => value[field.key])
        .map((field) => [field.key, value[field.key]]),
    );
    let result;
    try {
      result = await api("/settings/ai/test", {
        method: "POST",
        body: { service: service.id, values },
      });
    } catch (error) {
      result = { ok: false, message: error.message };
    }
    setTests((prev) => ({ ...prev, [service.id]: result }));
  };

  // Fallbacks run in the order they are listed here.
  const toggleFallback = (id, on) =>
    ai.set({
      fallbacks: AI_MODEL_PROVIDERS.map((entry) => entry.id).filter(
        (entryId) => (entryId === id ? on : value.fallbacks.includes(entryId)),
      ),
    });

  const save = async () => (await ai.save()) && onSaved();

  const status = active
    ? `In use: ${active.label} (${active.model})${fallbacks.length ? `, then ${fallbacks.map((entry) => `${entry.label} (${entry.model})`).join(", then ")} when it’s busy` : ""}.${
        ocr
          ? ` ${ocr.label} ${ocr.mode === "always" ? "reads every file first" : "reads files the model can’t open"}.`
          : ""
      }`
    : "Off. Applicants and staff see no AI notes; everything else works as usual.";

  return (
    <div className="space-y-6">
      <Panel
        title="How documents are read"
        description={
          value.enabled === false
            ? "AI analysis is switched off for everyone. Applicants and staff see no AI notes; everything else works as usual."
            : status
        }
      >
        <div className="space-y-5">
          <Toggle
            id="ai-enabled"
            label="AI analysis"
            description="Checks uploaded documents and prescreens applications. Applicants can’t turn it on or off; this switch decides for everyone."
            checked={value.enabled !== false}
            onChange={(enabled) => ai.set({ enabled })}
          />
          <Toggle
            id="ai-insights"
            label="AI insights"
            description={
              value.enabled === false
                ? "Off while AI analysis is off."
                : "The AI’s review of each application: a score, a recommendation, a summary and flags on the case, and guidance for applicants before they submit. Off, documents are still read and the policy rules still run."
            }
            checked={value.enabled !== false && value.insights !== false}
            disabled={value.enabled === false}
            onChange={(insights) => ai.set({ insights })}
          />
          <div className="grid gap-4 sm:grid-cols-2">
            <Field id="ai-provider" label="Model">
              <Select
                id="ai-provider"
                value={value.provider}
                onChange={(event) => ai.set({ provider: event.target.value })}
              >
                <option value="environment">
                  As set in the environment (AI_PROVIDER={environment.provider})
                </option>
                {AI_MODEL_PROVIDERS.map((entry) => (
                  <option key={entry.id} value={entry.id}>
                    {entry.label}
                    {ready(entry) ? "" : " (not set up)"}
                  </option>
                ))}
                <option value="off">Off</option>
              </Select>
            </Field>
          </div>
          {chosen && !ready(chosen) ? (
            <p className="flex items-start gap-2 text-sm text-warning">
              <AlertTriangle
                className="mt-0.5 size-4 shrink-0"
                aria-hidden="true"
              />
              Fill in the {connectionLabel(chosen)} connection below, or AI
              checks stay off.
            </p>
          ) : null}
          <Toggle
            id="ai-fallback"
            label="Fall back when the model is busy"
            description="When the chosen model is overloaded, rate-limited or doesn’t answer in time, the same check goes to these, in this order. Ones not set up are skipped."
            checked={value.fallback}
            onChange={(fallback) => ai.set({ fallback })}
          />
          {value.fallback ? (
            <fieldset className="grid gap-2 sm:grid-cols-2">
              <legend className="sr-only">Fallback models</legend>
              {AI_MODEL_PROVIDERS.filter((entry) => entry.id !== chosenId).map(
                (entry) => (
                  <label
                    key={entry.id}
                    className="flex cursor-pointer items-center gap-2 text-sm text-foreground"
                  >
                    <input
                      type="checkbox"
                      checked={value.fallbacks.includes(entry.id)}
                      onChange={(event) =>
                        toggleFallback(entry.id, event.target.checked)
                      }
                      className="accent-[hsl(var(--primary))]"
                    />
                    {entry.label}
                    {ready(entry) ? null : (
                      <span className="text-muted-foreground">
                        (not set up)
                      </span>
                    )}
                  </label>
                ),
              )}
            </fieldset>
          ) : null}
          <div className="grid gap-4 border-t pt-5 sm:grid-cols-2">
            <Field
              id="ai-ocr"
              label="OCR step"
              hint="Reads the text out of each file before the model sees it. Lets a model that can’t open PDFs check them."
            >
              <Select
                id="ai-ocr"
                value={value.ocr}
                onChange={(event) => ai.set({ ocr: event.target.value })}
              >
                <option value="off">None</option>
                {OCR_ENGINES.map((entry) => (
                  <option key={entry.id} value={entry.id}>
                    {entry.label}
                    {ready(entry) ? "" : " (not set up)"}
                  </option>
                ))}
              </Select>
            </Field>
            {ocrEngine ? (
              <Field id="ai-ocr-mode" label="Run it">
                <Select
                  id="ai-ocr-mode"
                  value={value.ocrMode}
                  onChange={(event) => ai.set({ ocrMode: event.target.value })}
                >
                  <option value="when_needed">
                    Only for files the model can’t open
                  </option>
                  <option value="always">
                    For every file, alongside the file
                  </option>
                </Select>
              </Field>
            ) : null}
          </div>
          {ocrEngine && !ready(ocrEngine) ? (
            <p className="flex items-start gap-2 text-sm text-warning">
              <AlertTriangle
                className="mt-0.5 size-4 shrink-0"
                aria-hidden="true"
              />
              Fill in the {connectionLabel(ocrEngine)} connection below, or the
              OCR step is skipped.
            </p>
          ) : ocrEngine?.hint ? (
            <p className="text-xs text-muted-foreground">{ocrEngine.hint}</p>
          ) : null}
        </div>
        <FormError message={ai.error} />
        <SaveBar dirty={ai.dirty} saving={ai.saving} onSave={save} />
      </Panel>

      <Panel
        title="Connections"
        description="Keys are stored encrypted and never shown again. A field left blank uses its environment variable, if one is set. Test buttons use what is typed here, before saving."
      >
        <div className="space-y-3">
          {AI_CONNECTIONS.map((connection) => {
            const services = AI_SERVICES.filter(
              (service) => service.connection === connection.id,
            );
            const setUp = connection.fields
              .filter((field) => field.required)
              .every((field) => has(field.key));
            return (
              <details
                key={connection.id}
                open={inUse.has(connection.id)}
                className="rounded-lg border p-4"
              >
                <summary className="cursor-pointer text-sm font-medium text-foreground">
                  {connection.label}
                  <span
                    className={cn(
                      "ml-2 text-xs font-normal",
                      setUp ? "text-success" : "text-muted-foreground",
                    )}
                  >
                    {setUp ? "Set up" : "Not set up"}
                  </span>
                </summary>
                {connection.hint ? (
                  <p className="mt-2 text-xs text-muted-foreground">
                    {connection.hint}
                  </p>
                ) : null}
                <div className="mt-4 grid gap-4 sm:grid-cols-2">
                  {connection.fields.map((field) => (
                    <AiFieldInput
                      key={field.key}
                      field={field}
                      value={value}
                      fromEnv={envSet.has(field.key)}
                      onChange={(fieldValue) =>
                        ai.set({ [field.key]: fieldValue })
                      }
                    />
                  ))}
                </div>
                <div className="mt-4 flex flex-wrap gap-2">
                  {services.map((service) => (
                    <Button
                      key={service.id}
                      variant="outline"
                      size="sm"
                      onClick={() => runTest(service)}
                      disabled={tests[service.id]?.pending || !ready(service)}
                    >
                      {tests[service.id]?.pending ? (
                        <Loader2 className="animate-spin" />
                      ) : (
                        <PlugZap />
                      )}
                      Test {service.label}
                    </Button>
                  ))}
                </div>
                <div className="mt-3 space-y-2 empty:hidden">
                  {services.map((service) =>
                    tests[service.id] && !tests[service.id].pending ? (
                      <TestResult key={service.id} result={tests[service.id]} />
                    ) : null,
                  )}
                </div>
              </details>
            );
          })}
        </div>
        <FormError message={ai.error} />
        <SaveBar dirty={ai.dirty} saving={ai.saving} onSave={save} />
      </Panel>
    </div>
  );
}

// ---------------------------------------------------------------------------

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

function RetentionTab({ initial, notify }) {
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

function SecurityTab({ initial, notify }) {
  const group = useSettingGroup("security", initial, notify);
  const roles = group.value.requireTwoFactorRoles || [];
  const toggle = (role) =>
    group.set({
      requireTwoFactorRoles: roles.includes(role)
        ? roles.filter((entry) => entry !== role)
        : [...roles, role],
    });
  return (
    <Panel
      title="Two-step sign-in"
      description="Staff in these roles must use an authenticator app code as well as their password. Anyone without it set up is asked to do so before they can continue."
    >
      <div className="grid gap-2 sm:grid-cols-2">
        {registeredRoles().map(({ key: role }) => (
          <label
            key={role}
            className="flex cursor-pointer items-center gap-3 rounded-lg border p-3 text-sm"
          >
            <input
              type="checkbox"
              checked={roles.includes(role)}
              onChange={() => toggle(role)}
              className="size-4 accent-[hsl(var(--primary))]"
            />
            {roleLabel(role)}
          </label>
        ))}
      </div>
      <p className="mt-4 text-sm text-muted-foreground">
        Recommended for administrators and loan officers. Make sure you have set
        it up yourself first, from your profile.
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

// ---------------------------------------------------------------------------

const LEGAL_LABELS = {
  terms: "Terms and conditions",
  privacy: "Privacy notice",
};

function LegalTab({ notify, onPublished }) {
  const [kind, setKind] = useState("terms");
  const [state, setState] = useState({ status: "loading" });
  const [form, setForm] = useState({ title: "", body: "" });
  const [busy, setBusy] = useState(null);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    setState({ status: "loading" });
    try {
      const data = await api(`/admin/legal/${kind}`);
      setState({ status: "ready", ...data });
      const source = data.draft || data.published;
      setForm({ title: source.title, body: source.body });
    } catch (loadError) {
      setState({ status: "error", message: loadError.message });
    }
  }, [kind]);

  useEffect(() => {
    load();
  }, [load]);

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

  if (state.status !== "ready") {
    return state.status === "error" ? (
      <FormError message={state.message} />
    ) : (
      <Loader2
        className="size-5 animate-spin text-muted-foreground"
        aria-label="Loading"
      />
    );
  }

  const source = state.draft || state.published;
  const dirty = form.title !== source.title || form.body !== source.body;
  const editing = Boolean(state.draft) || dirty;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        {Object.entries(LEGAL_LABELS).map(([value, label]) => (
          <button
            key={value}
            type="button"
            onClick={() => setKind(value)}
            aria-pressed={kind === value}
            className={cn(
              "rounded-md px-3 py-1.5 text-sm font-medium",
              kind === value
                ? "bg-card text-foreground shadow-sm ring-1 ring-border"
                : "text-muted-foreground hover:text-foreground",
            )}
          >
            {label}
          </button>
        ))}
        <p className="ml-auto text-sm text-muted-foreground">
          In force: version {state.published.version}, published{" "}
          {dateTime(state.published.publishedAt)}
        </p>
      </div>
      {state.placeholder ? (
        <p className="flex items-start gap-2 rounded-lg border border-warning/40 bg-warning/10 p-3 text-sm">
          <AlertTriangle
            className="mt-0.5 size-4 shrink-0 text-warning"
            aria-hidden="true"
          />
          Applicants are seeing the built-in placeholder wording. Replace it
          with the lender’s approved text and publish.
        </p>
      ) : null}
      <div className="grid gap-6 xl:grid-cols-2">
        <Panel
          title={editing ? "Draft" : "Edit"}
          description="Blank lines separate paragraphs. Start a line with ## for a heading, or - for a list item."
        >
          <div className="space-y-4">
            <Field id="legal-title" label="Title">
              <Input
                id="legal-title"
                value={form.title}
                onChange={(event) =>
                  setForm((prev) => ({ ...prev, title: event.target.value }))
                }
              />
            </Field>
            <Field id="legal-body" label="Text">
              <textarea
                id="legal-body"
                rows={18}
                value={form.body}
                onChange={(event) =>
                  setForm((prev) => ({ ...prev, body: event.target.value }))
                }
                className="w-full rounded-md border border-input bg-background px-3 py-2 font-mono text-xs leading-relaxed focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              />
            </Field>
          </div>
          <FormError message={error} />
          <div className="mt-5 flex flex-wrap justify-end gap-2 border-t pt-4">
            {state.draft ? (
              <Button
                variant="ghost"
                size="sm"
                onClick={() =>
                  run("discard", async () => {
                    await api(`/admin/legal/${kind}/draft`, {
                      method: "DELETE",
                    });
                    notify("Draft discarded");
                    await load();
                  })
                }
                disabled={Boolean(busy)}
              >
                <Undo2 />
                Discard draft
              </Button>
            ) : null}
            <Button
              variant="outline"
              size="sm"
              disabled={!dirty || Boolean(busy)}
              onClick={() =>
                run("save", async () => {
                  await api(`/admin/legal/${kind}/draft`, {
                    method: "PUT",
                    body: form,
                  });
                  notify("Draft saved");
                  await load();
                })
              }
            >
              {busy === "save" ? <Loader2 className="animate-spin" /> : null}
              Save draft
            </Button>
            <Button
              size="sm"
              disabled={!editing || Boolean(busy)}
              onClick={() =>
                run("publish", async () => {
                  if (dirty)
                    await api(`/admin/legal/${kind}/draft`, {
                      method: "PUT",
                      body: form,
                    });
                  const { published } = await api(
                    `/admin/legal/${kind}/publish`,
                    { method: "POST" },
                  );
                  notify(
                    `Version ${published.version} is now what applicants see`,
                  );
                  await load();
                  onPublished();
                })
              }
            >
              {busy === "publish" ? (
                <Loader2 className="animate-spin" />
              ) : (
                <Rocket />
              )}
              Publish
            </Button>
          </div>
        </Panel>
        <Panel
          title="Preview"
          description="What applicants see before they submit."
        >
          <h3 className="text-base font-semibold text-foreground">
            {form.title}
          </h3>
          <SimpleText
            text={form.body}
            className="mt-3 text-sm leading-relaxed text-muted-foreground"
          />
        </Panel>
      </div>
      {state.history.length > 1 ? (
        <Panel title="Earlier versions">
          <ul className="space-y-1 text-sm">
            {state.history.map((entry) => (
              <li key={entry.id} className="text-muted-foreground">
                <span className="font-medium text-foreground">
                  Version {entry.version}
                </span>
                , {entry.status === "published" ? "in force" : "retired"},
                published {dateTime(entry.publishedAt)}
              </li>
            ))}
          </ul>
          <p className="mt-2 text-xs text-muted-foreground">
            Each application records the versions its applicant accepted.
          </p>
        </Panel>
      ) : null}
    </div>
  );
}

// ---------------------------------------------------------------------------

function SampleData({ notify }) {
  const [busy, setBusy] = useState(null);
  const run = async (key, path, message) => {
    setBusy(key);
    try {
      const result = await api(path, { method: "POST", body: { count: 60 } });
      notify(message(result));
    } catch (error) {
      notify(error.message, { tone: "error" });
    } finally {
      setBusy(null);
    }
  };
  return (
    <Panel
      title="Sample data"
      description="Demo access is on here. Fill the workspace with realistic applications to show it off."
    >
      <div className="flex flex-wrap gap-2">
        <Button
          variant="outline"
          onClick={() =>
            run(
              "seed",
              "/demo/seed",
              (result) => `Added ${result.created} sample applications`,
            )
          }
          disabled={Boolean(busy)}
        >
          {busy === "seed" ? (
            <Loader2 className="animate-spin" />
          ) : (
            <Database />
          )}
          Add 60 sample applications
        </Button>
        <Button
          variant="ghost"
          onClick={() =>
            run(
              "clear",
              "/demo/clear",
              (result) => `Removed ${result.removed} sample applications`,
            )
          }
          disabled={Boolean(busy)}
        >
          {busy === "clear" ? <Loader2 className="animate-spin" /> : <Trash2 />}
          Clear sample data
        </Button>
      </div>
    </Panel>
  );
}
