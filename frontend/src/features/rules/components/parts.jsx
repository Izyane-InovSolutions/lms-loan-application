import React from "react";
import { Badge } from "@/shared/ui/badge";
import { cn } from "@/shared/lib/utils";

export const DIFF_TONE = {
  added: "text-success",
  changed: "text-warning",
  removed: "text-destructive",
};

export const OUTCOME_TONE = {
  decline: "text-destructive",
  refer: "text-warning",
  warn: "text-muted-foreground",
  not_eligible: "text-primary",
};

/** A labelled on/off switch. Shows a matching status badge next to it. */
export function StatusToggle({ enabled, onToggle, label, disabled = false }) {
  return (
    <div className="flex items-center gap-2">
      <StatusBadge enabled={enabled} />
      <button
        type="button"
        role="switch"
        aria-checked={enabled}
        aria-label={enabled ? `Disable ${label}` : `Enable ${label}`}
        title={enabled ? `Disable ${label}` : `Enable ${label}`}
        onClick={() => onToggle(!enabled)}
        disabled={disabled}
        className={cn(
          "relative inline-flex h-5 w-9 shrink-0 items-center rounded-full transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2",
          enabled ? "bg-[hsl(var(--primary))]" : "bg-muted-foreground/30",
          disabled && "cursor-not-allowed opacity-50",
        )}
      >
        <span
          className={cn(
            "inline-block size-4 rounded-full bg-white shadow transition-transform",
            enabled ? "translate-x-4" : "translate-x-0.5",
          )}
        />
      </button>
    </div>
  );
}

/** A pill that reads Enabled or Disabled. */
export function StatusBadge({ enabled }) {
  return enabled ? (
    <Badge variant="success">Enabled</Badge>
  ) : (
    <Badge variant="outline" className="text-muted-foreground">
      Disabled
    </Badge>
  );
}

