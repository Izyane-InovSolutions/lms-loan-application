import React, { useState } from "react"
import { Send } from "lucide-react"
import { Button } from "@/shared/ui/button"
import { Input } from "@/shared/ui/input"
import { Select } from "@/shared/ui/select"
import { cn } from "@/shared/lib/utils"
import { useTestConnection } from "../api";
import { Toggle, SaveBar, useSettingGroup, SecretField } from "../components/settingsKit"
import { Field, FormError, Panel } from "@/shared/ui/workspace"

export function NotificationsTab({ settings, integrations, notify }) {
  const prefs = useSettingGroup(
    "notifications",
    settings.notifications,
    notify,
  );
  const sms = useSettingGroup("sms", settings.sms, notify);
  const testSms = useTestConnection("sms");
  const [phone, setPhone] = useState("");
  const [test, setTest] = useState(null);

  const sendTest = async () => {
    setTest(null);
    try {
      setTest(
        await testSms.mutateAsync({ phone }),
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
