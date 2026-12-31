import React, { useState } from "react";
import type { CommandResult } from "../types";

export interface CommandPaletteProps {
  onExecute: (text: string, dryRun: boolean) => Promise<CommandResult>;
  recentCommands: CommandResult[];
}

export const CommandPalette: React.FC<CommandPaletteProps> = ({
  onExecute,
  recentCommands,
}) => {
  const [text, setText] = useState("");
  const [dryRun, setDryRun] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [lastResult, setLastResult] = useState<CommandResult | null>(null);

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    const trimmed = text.trim();
    if (!trimmed) return;
    setSubmitting(true);
    setError(null);
    try {
      const result = await onExecute(trimmed, dryRun);
      setLastResult(result);
      setText("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to run command");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <section aria-label="Command Palette" className="panel">
      <h2>Command Palette</h2>
      <form onSubmit={handleSubmit}>
        <label htmlFor="command-input">Command</label>
        <input
          id="command-input"
          type="text"
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder="e.g., organize downloads or create a note..."
          disabled={submitting}
        />
        <label>
          <input
            type="checkbox"
            checked={dryRun}
            onChange={(e) => setDryRun(e.target.checked)}
            disabled={submitting}
          />
          Dry run
        </label>
        <button type="submit" disabled={submitting || !text.trim()}>
          {submitting ? "Running..." : "Run Command"}
        </button>
      </form>

      {error && (
        <div role="alert" className="error-banner">
          {error}
        </div>
      )}

      {lastResult && (
        <div className="command-result" data-testid="command-result">
          <p>
            <strong>Intent:</strong> {lastResult.intent} ({lastResult.risk_level} risk)
          </p>
          <p>
            <strong>Status:</strong> {lastResult.status}
          </p>
          <p>{lastResult.output}</p>
          <ol>
            {lastResult.plan.map((step, idx) => (
              <li key={idx}>{step}</li>
            ))}
          </ol>
        </div>
      )}

      {recentCommands.length > 0 && (
        <div>
          <h3>Recent Commands</h3>
          <ul>
            {recentCommands.slice(0, 5).map((cmd) => (
              <li key={cmd.id}>
                <span>{cmd.text}</span> — <em>{cmd.status}</em>
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
};
