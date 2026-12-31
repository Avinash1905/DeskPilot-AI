import React, { useState } from "react";
import type { Workflow, WorkflowStep } from "../types";

export interface WorkflowPanelProps {
  workflows: Workflow[];
  onCreateWorkflow: (name: string, description: string, steps: WorkflowStep[]) => Promise<void>;
  onRunWorkflow: (workflowId: string) => Promise<void>;
}

export const WorkflowPanel: React.FC<WorkflowPanelProps> = ({
  workflows,
  onCreateWorkflow,
  onRunWorkflow,
}) => {
  const [name, setName] = useState("");
  const [actionsText, setActionsText] = useState("scan_files, summarize_report");
  const [busy, setBusy] = useState(false);

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    const trimmed = name.trim();
    const rawActions = actionsText
      .split(",")
      .map((item) => item.trim())
      .filter(Boolean);
    if (!trimmed || rawActions.length === 0) return;

    const steps: WorkflowStep[] = rawActions.map((action, index) => ({
      id: `step_${index + 1}`,
      action,
      depends_on: index === 0 ? [] : [`step_${index}`],
    }));

    setBusy(true);
    try {
      await onCreateWorkflow(trimmed, "", steps);
      setName("");
    } finally {
      setBusy(false);
    }
  };

  return (
    <section aria-label="Workflow Builder" className="panel">
      <h2>Workflows</h2>
      <form onSubmit={handleSubmit}>
        <input
          aria-label="Workflow name"
          type="text"
          value={name}
          onChange={(e) => setName(e.target.value)}
          placeholder="Workflow name"
          disabled={busy}
        />
        <input
          aria-label="Workflow steps"
          type="text"
          value={actionsText}
          onChange={(e) => setActionsText(e.target.value)}
          placeholder="Comma-separated step actions"
          disabled={busy}
        />
        <button type="submit" disabled={busy || !name.trim()}>
          Create Workflow
        </button>
      </form>

      {workflows.length === 0 ? (
        <p>No workflows defined.</p>
      ) : (
        <ul>
          {workflows.map((wf) => (
            <li key={wf.id}>
              <div>
                <strong>{wf.name}</strong> ({wf.execution_order.join(" → ")})
              </div>
              <button type="button" onClick={() => void onRunWorkflow(wf.id)}>
                Run Now
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
};
