import React, { useEffect } from "react"
import { useSearchParams } from "react-router-dom"
import { AlertTriangle, Archive, BookOpen, Combine, Database, DatabaseZap, FileText, Gauge, Handshake, IdCard, Landmark, Loader2, MessageSquare, Package, Palette, PlugZap, Scale, ScanText, ShieldCheck, Workflow } from "lucide-react"
import { Select } from "@/shared/ui/select"
import { TabsList, TabsTrigger } from "@/shared/ui/tabs"
import { cn } from "@/shared/lib/utils"
import { PRESERVE_CASE } from "@/shared/lib/upperCaseInput"
import { useLoanPolicies, useRefreshSettings, useSettings } from "../api"
import { useAuth } from '@/features/auth'
import { FormError, PageHeader, useToast } from "@/shared/ui/workspace"
import { DocumentTemplatesTab } from "../tabs/DocumentTemplatesTab"
import { BrandingTab } from "../tabs/BrandingTab"
import { CrbTab } from "../tabs/CrbTab"
import { KycTab } from "../tabs/KycTab"
import { LoanPoliciesTab } from "../tabs/LoanPoliciesTab"
import { ProductsTab } from "@/features/products"
import { PartnersTab } from "@/features/partners"
import { DangerZoneTab } from "../tabs/DangerZoneTab"
import { WorkflowTab } from "../tabs/WorkflowTab";
import { LmsTab } from "../tabs/LmsTab";
import { LedgerTab } from "../tabs/LedgerTab";
import { DataSourcesTab } from "../tabs/DataSourcesTab";
import { ZraTab } from "../tabs/ZraTab";
import { NotificationsTab } from "../tabs/NotificationsTab";
import { AiTab } from "../tabs/AiTab";
import { RetentionTab } from "../tabs/RetentionTab";
import { SecurityTab } from "../tabs/SecurityTab";
import { LegalTab } from "../tabs/LegalTab";
import { SampleData } from "../tabs/SampleData";

/*
 * The settings sections, in groups. On larger screens the groups are line tabs with the
 * selected group's sections as a second row of tabs below; on a phone they are one grouped
 * dropdown. Choosing a group opens its first section. `hint` is the line shown
 * under the section's name, so an admin knows they are in the right place. `preserveCase` keeps a
 * section's fields as typed (addresses, usernames, codes and JSON for other systems), where the
 * rest of the app upper-cases what is typed (shared/lib/upperCaseInput.js).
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
      { id: "kyc", label: "Customer records", icon: IdCard, hint: "Your KYC platform, to look up applicants and fill in their forms.", preserveCase: true },
      { id: "crb", label: "Credit bureau", icon: Gauge, hint: "Which bureau to use, when reports are pulled, and consent.", preserveCase: true },
      { id: "ai", label: "AI", icon: ScanText, hint: "AI document checks and AI insights on applications.", preserveCase: true },
      { id: "zra", label: "ZRA Web Services", icon: Landmark, hint: "Verifying NRCs, TPINs and passports with ZRA.", preserveCase: true },
    ],
  },
  {
    label: "Connections",
    tabs: [
      { id: "lms", label: "LMS connection", icon: PlugZap, hint: "Handing approved applications to the loan management system.", preserveCase: true },
      { id: "ledger", label: "Ledger connections", icon: BookOpen, hint: "Posting loan payouts, fees and insurance to your accounting ledgers.", preserveCase: true },
      { id: "dataSources", label: "Data sources", icon: DatabaseZap, hint: "Where loan products, collateral types and collateral items come from.", preserveCase: true },
      { id: "notifications", label: "Notifications and SMS", icon: MessageSquare, hint: "Emails and texts to applicants and staff.", preserveCase: true },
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

export function SettingsPage() {
  const notify = useToast();
  const { demoEnabled, user, features } = useAuth();
  const [params, setParams] = useSearchParams();
  const settingsQuery = useSettings();
  const load = useRefreshSettings();
  const state = settingsQuery.data || {};
  const tab = params.get("tab") || "workflow";
  // The rules for buyouts and clearance letters; null on a server without them, and while they load.
  const loanPoliciesQuery = useLoanPolicies();
  const loanPolicies = loanPoliciesQuery.data ?? null;
  const loanPoliciesError = loanPoliciesQuery.isError ? loanPoliciesQuery.error.message : "";
  useEffect(() => {
    if (loanPoliciesError) notify(`The rules for buyouts couldn’t be loaded. ${loanPoliciesError}`, { tone: "error" });
  }, [loanPoliciesError, notify]);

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

      {!settingsQuery.data ? (
        settingsQuery.isError ? (
          <FormError message={settingsQuery.error.message} />
        ) : (
          <p className="flex items-center gap-2 text-sm text-muted-foreground">
            <Loader2 className="size-4 animate-spin" aria-hidden="true" />
            Loading settings…
          </p>
        )
      ) : (
        <div {...(current?.preserveCase ? { [PRESERVE_CASE]: "" } : {})}>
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
            <LoanPoliciesTab overview={loanPolicies} notify={notify} />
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
            <LegalTab notify={notify} />
          ) : null}
          {tab === "demo" && demoEnabled ? (
            <SampleData notify={notify} />
          ) : null}
          {tab === "danger" && user?.role === "admin" && features?.dataWipe ? (
            <DangerZoneTab notify={notify} />
          ) : null}
        </div>
      )}
    </div>
  );
}
