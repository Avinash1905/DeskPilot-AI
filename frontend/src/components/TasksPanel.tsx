import React, { useState } from "react";
import type { AgentTask } from "../types";

export interface TasksPanelProps {
  tasks: AgentTask[];
  onCreateTask: (goal: string) => Promise<void>;
  onCancelTask: (taskId: string) => Promise<void>;
}

const TERMINAL_STATUSES = new Set(["completed", "failed", "cancelled"]);

export const TasksPanel: React.FC<TasksPanelProps> = ({
  tasks,
  onCreateTask,
  onCancelTask,
}) => {
  const [goal, setGoal] = useState("");
  const [busy, setBusy] = useState(false);

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    const trimmed = goal.trim();
    if (!trimmed) return;
    setBusy(true);
    try {
      await onCreateTask(trimmed);
      setGoal("");
    } finally {
      setBusy(false);
    }
  };

  return (
    <section aria-label="Active Tasks" className="panel">
      <h2>Active Tasks</h2>
      <form onSubmit={handleSubmit}>
        <input
          aria-label="New task goal"
          type="text"
          value={goal}
          onChange={(e) => setGoal(e.target.value)}
          placeholder="Describe an autonomous agent goal..."
          disabled={busy}
        />
        <button type="submit" disabled={busy || !goal.trim()}>
          Start Task
        </button>
      </form>

      {tasks.length === 0 ? (
        <p>No active tasks.</p>
      ) : (
        <ul>
          {tasks.map((task) => {
            const isTerminal = TERMINAL_STATUSES.has(task.status);
            return (
              <li key={task.id} data-testid={`task-${task.id}`}>
                <div>
                  <strong>{task.goal}</strong> ({task.status})
                </div>
                <div>
                  Steps: {task.steps_completed}/{task.max_steps} | Tokens:{" "}
                  {task.tokens_used}/{task.token_budget}
                </div>
                {!isTerminal && (
                  <button
                    type="button"
                    onClick={() => void onCancelTask(task.id)}
                  >
                    Cancel
                  </button>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
};
