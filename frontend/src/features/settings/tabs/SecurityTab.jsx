import React from "react"
import { registeredRoles, roleLabel } from "@/domain/roles"
import { SaveBar, useSettingGroup } from "../components/settingsKit"
import { FormError, Panel } from "@/shared/ui/workspace"

export function SecurityTab({ initial, notify }) {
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
