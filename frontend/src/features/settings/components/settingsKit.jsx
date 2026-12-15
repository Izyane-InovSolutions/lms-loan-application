import { useEffect, useState } from "react";
import { Loader2 } from "lucide-react";

import { Button } from "@/shared/ui/button";
import { Input } from "@/shared/ui/input";
import { cn } from "@/shared/lib/utils";
import { api } from '@/shared/api/client';
import { Field } from "@/shared/ui/workspace";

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
