import React from "react";
import { Link } from "react-router-dom";
import { cn } from "@/shared/lib/utils";
import { Panel } from "@/shared/ui/workspace";

export const OUTCOME_KEYS = ["pass", "refer", "decline"];
export const OUTCOME_NAMES = { pass: "Pass", refer: "Refer", decline: "Decline" };

/** Before/after split of recent applications, and the ones that would change. */
export function SimulationResult({ simulation }) {
  if (!simulation.sample) {
    return (
      <Panel title="Trial run">
        No prescreened applications yet to try the rules on.
      </Panel>
    );
  }
  return (
    <Panel
      title="Trial run"
      description={`The last ${simulation.sample} prescreened applications, replayed with these policies.`}
    >
      <div className="grid gap-4 sm:grid-cols-3">
        {OUTCOME_KEYS.map((key) => {
          const before = simulation.current[key];
          const after = simulation.proposed[key];
          const delta = after - before;
          return (
            <div key={key} className="rounded-lg border p-4">
              <p className="text-xs text-muted-foreground">
                {OUTCOME_NAMES[key]}
              </p>
              <p className="mt-1 text-2xl font-semibold tabular-nums text-foreground">
                {after}
                <span
                  className={cn(
                    "ml-2 text-sm font-medium",
                    delta === 0
                      ? "text-muted-foreground"
                      : delta > 0
                        ? key === "pass"
                          ? "text-success"
                          : "text-warning"
                        : key === "pass"
                          ? "text-warning"
                          : "text-success",
                  )}
                >
                  {delta === 0
                    ? "no change"
                    : `${delta > 0 ? "+" : ""}${delta}`}
                </span>
              </p>
              <p className="text-xs text-muted-foreground">was {before}</p>
            </div>
          );
        })}
      </div>
      {simulation.changedCount ? (
        <div className="mt-4">
          <p className="text-sm font-medium text-foreground">
            {simulation.changedCount}{" "}
            {simulation.changedCount === 1
              ? "application would change"
              : "applications would change"}
          </p>
          <ul className="mt-2 max-h-56 space-y-1 overflow-y-auto text-sm">
            {simulation.changed.map((row) => (
              <li key={row.id} className="flex flex-wrap gap-x-2">
                <Link
                  to={`/admin/applications/${row.id}`}
                  className="font-medium text-primary hover:underline"
                >
                  {row.reference}
                </Link>
                <span className="text-muted-foreground">
                  {row.applicantName}: {OUTCOME_NAMES[row.from]} to{" "}
                  {OUTCOME_NAMES[row.to]}
                </span>
              </li>
            ))}
          </ul>
        </div>
      ) : (
        <p className="mt-4 text-sm text-muted-foreground">
          No outcome would change.
        </p>
      )}
    </Panel>
  );
}
