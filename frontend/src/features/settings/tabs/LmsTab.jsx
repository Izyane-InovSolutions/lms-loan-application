import React, { useState } from "react"
import { AlertTriangle, Check, Loader2, PlugZap } from "lucide-react"
import { Button } from "@/shared/ui/button"
import { Input } from "@/shared/ui/input"
import { cn } from "@/shared/lib/utils"
import { api } from '@/shared/api/client'
import { Toggle, SaveBar, useSettingGroup, SecretField } from "../components/settingsKit"
import { WorkflowPointer } from "./WorkflowTab"
import { Field, FormError, Panel } from "@/shared/ui/workspace"

export function LmsTab({ settings, integrations, notify, onSaved }) {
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
