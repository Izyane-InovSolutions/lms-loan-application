import React, { useState } from "react"
import { Database, Loader2, Trash2 } from "lucide-react"
import { Button } from "@/shared/ui/button"
import { useDemoData } from "../api";
import { Panel } from "@/shared/ui/workspace"

export function SampleData({ notify }) {
  const [busy, setBusy] = useState(null);
  const demo = { seed: useDemoData("seed"), clear: useDemoData("clear") };
  const run = async (key, action, message) => {
    setBusy(key);
    try {
      const result = await demo[action].mutateAsync();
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
              "seed",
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
              "clear",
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
