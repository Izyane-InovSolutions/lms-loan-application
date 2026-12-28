import React from "react";
import { MapPin, Plus, Trash2 } from "lucide-react";

import { Button } from "@/shared/ui/button";
import { Input } from "@/shared/ui/input";
import { cn } from "@/shared/lib/utils";
import { EmptyState, Field, FormError, Panel } from "@/shared/ui/workspace";
import { SaveBar, Toggle, useSettingGroup } from '@/features/settings';

const blankBranch = () => ({ id: "", name: "", town: "", phone: "", active: true, isNew: true });

/**
 * Branches → Manage branches: the lender's branches (src/domain/branches.js). A branch is retired
 * (switched off) rather than removed once staff or applications use it: it then isn't offered
 * on the application form or in Team, but keeps its cases and staff. The server says so
 * when a removal isn't allowed.
 */
export function BranchesTab({ settings, notify, onSaved }) {
  const group = useSettingGroup("branches", settings.branches, notify);
  const list = group.value.list || [];
  const update = (at, changes) => group.set({ list: list.map((branch, i) => (i === at ? { ...branch, ...changes } : branch)) });
  const save = async () => {
    const saved = await group.save({ list: list.map(({ isNew: _isNew, ...branch }) => branch) });
    if (saved) onSaved();
  };

  return (
    <Panel
      title="Manage branches"
      description="Where applications are handled. Staff assigned to a branch see only that branch's applications; staff without one, and administrators, see every branch. Customers can name their nearest branch on the application form."
    >
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <p className="text-sm text-muted-foreground">
          {list.length} {list.length === 1 ? "branch" : "branches"} · {list.filter((branch) => branch.active !== false).length} active
        </p>
        <Button size="sm" onClick={() => group.set({ list: [...list, blankBranch()] })}>
          <Plus />
          Add a branch
        </Button>
      </div>

      {list.length ? (
        <ul className="space-y-3">
          {list.map((branch, index) => (
            <li key={branch.id || `new-${index}`} className={cn("rounded-lg border p-4", branch.active === false && "bg-muted/30")}>
              <div className="grid gap-4 sm:grid-cols-3">
                <Field id={`branch-name-${index}`} label="Branch name">
                  <Input autoCapitalize="words" id={`branch-name-${index}`} value={branch.name} onChange={(event) => update(index, { name: event.target.value })} placeholder="Lusaka Main" />
                </Field>
                <Field id={`branch-town-${index}`} label="Town">
                  <Input autoCapitalize="words" id={`branch-town-${index}`} value={branch.town} onChange={(event) => update(index, { town: event.target.value })} placeholder="Lusaka" />
                </Field>
                <Field id={`branch-phone-${index}`} label="Phone">
                  <Input id={`branch-phone-${index}`} type="tel" value={branch.phone} onChange={(event) => update(index, { phone: event.target.value })} placeholder="0211 000000" />
                </Field>
              </div>
              <div className="mt-4 flex flex-wrap items-center justify-between gap-3">
                <Toggle
                  id={`branch-active-${index}`}
                  label="Open"
                  description={branch.active !== false ? "" : "Retired: not offered on the form or in Team. Its cases and staff stay."}
                  checked={branch.active !== false}
                  onChange={(active) => update(index, { active })}
                />
                <div className="flex items-center gap-3">
                  {branch.id && !branch.isNew ? <code className="rounded bg-muted px-1.5 py-0.5 text-xs text-muted-foreground">{branch.id}</code> : null}
                  <Button variant="ghost" size="sm" className="text-destructive hover:text-destructive" onClick={() => group.set({ list: list.filter((_, i) => i !== index) })}>
                    <Trash2 />
                    Remove
                  </Button>
                </div>
              </div>
            </li>
          ))}
        </ul>
      ) : (
        <EmptyState icon={MapPin} title="No branches yet">
          Add your branches to route applications and limit what branch staff see.
        </EmptyState>
      )}
      <FormError message={group.error} />
      <SaveBar dirty={group.dirty} saving={group.saving} onSave={save} />
    </Panel>
  );
}
