import React, { useCallback, useEffect, useState } from "react"
import { AlertTriangle, Loader2, Rocket, Undo2 } from "lucide-react"
import { Button } from "@/shared/ui/button"
import { Input } from "@/shared/ui/input"
import { cn } from "@/shared/lib/utils"
import { SimpleText } from "@/shared/lib/simpleText"
import { api } from '@/shared/api/client'
import { Field, FormError, Panel, dateTime } from "@/shared/ui/workspace"

const LEGAL_LABELS = {
  terms: "Terms and conditions",
  privacy: "Privacy notice",
};

export function LegalTab({ notify, onPublished }) {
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
