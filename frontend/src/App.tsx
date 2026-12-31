import React, { useCallback, useEffect, useState } from "react";
import { api, DeskPilotApiClient } from "./api";
import { ApprovalQueue } from "./components/ApprovalQueue";
import { AuditLog } from "./components/AuditLog";
import { CommandPalette } from "./components/CommandPalette";
import { NotesWidget } from "./components/NotesWidget";
import { TasksPanel } from "./components/TasksPanel";
import { WorkflowPanel } from "./components/WorkflowPanel";
import type {
  AgentTask,
  ApprovalItem,
  AuditEvent,
  CommandResult,
  NoteItem,
  Workflow,
  WorkflowStep,
} from "./types";

export interface AppProps {
  client?: DeskPilotApiClient;
}

export const App: React.FC<AppProps> = ({ client = api }) => {
  const [commands, setCommands] = useState<CommandResult[]>([]);
  const [tasks, setTasks] = useState<AgentTask[]>([]);
  const [workflows, setWorkflows] = useState<Workflow[]>([]);
  const [approvals, setApprovals] = useState<ApprovalItem[]>([]);
  const [auditEvents, setAuditEvents] = useState<AuditEvent[]>([]);
  const [notes, setNotes] = useState<NoteItem[]>([]);
  const [statusMessage, setStatusMessage] = useState<string>("Connecting...");
  const [error, setError] = useState<string | null>(null);

  const refreshAll = useCallback(async () => {
    try {
      const [cmds, taskList, wfList, aprList, audList, noteList] = await Promise.all([
        client.listCommands(),
        client.listTasks(),
        client.listWorkflows(),
        client.listApprovals(),
        client.listAudit(),
        client.listNotes(),
      ]);
      setCommands(cmds);
      setTasks(taskList);
      setWorkflows(wfList);
      setApprovals(aprList);
      setAuditEvents(audList);
      setNotes(noteList);
      setStatusMessage("Connected");
      setError(null);
    } catch (err) {
      setStatusMessage("Disconnected");
      setError(err instanceof Error ? err.message : "Failed to load workspace state");
    }
  }, [client]);

  useEffect(() => {
    void refreshAll();
  }, [refreshAll]);

  const handleExecuteCommand = async (text: string, dryRun: boolean) => {
    const result = await client.runCommand({ text, dry_run: dryRun });
    await refreshAll();
    return result;
  };

  const handleCreateTask = async (goal: string) => {
    await client.createTask(goal);
    await refreshAll();
  };

  const handleCancelTask = async (taskId: string) => {
    await client.cancelTask(taskId);
    await refreshAll();
  };

  const handleCreateWorkflow = async (
    name: string,
    description: string,
    steps: WorkflowStep[],
  ) => {
    await client.createWorkflow(name, description, steps);
    await refreshAll();
  };

  const handleRunWorkflow = async (workflowId: string) => {
    await client.runWorkflow(workflowId);
    await refreshAll();
  };

  const handleDecideApproval = async (
    approvalId: string,
    decision: "approved" | "denied",
    reason = "",
  ) => {
    await client.decideApproval(approvalId, decision, reason);
    await refreshAll();
  };

  const handleCreateNote = async (title: string, content: string) => {
    await client.createNote(title, content);
    await refreshAll();
  };

  const handleDeleteNote = async (noteId: string) => {
    await client.deleteNote(noteId);
    await refreshAll();
  };

  return (
    <div className="deskpilot-app">
      <header>
        <h1>DeskPilot-AI</h1>
        <span data-testid="connection-status">{statusMessage}</span>
        <button type="button" onClick={() => void refreshAll()}>
          Refresh
        </button>
      </header>

      {error && (
        <div role="alert" className="error-banner">
          {error}
        </div>
      )}

      <main className="dashboard-grid">
        <CommandPalette onExecute={handleExecuteCommand} recentCommands={commands} />
        <TasksPanel
          tasks={tasks}
          onCreateTask={handleCreateTask}
          onCancelTask={handleCancelTask}
        />
        <WorkflowPanel
          workflows={workflows}
          onCreateWorkflow={handleCreateWorkflow}
          onRunWorkflow={handleRunWorkflow}
        />
        <ApprovalQueue approvals={approvals} onDecide={handleDecideApproval} />
        <AuditLog events={auditEvents} />
        <NotesWidget
          notes={notes}
          onCreateNote={handleCreateNote}
          onDeleteNote={handleDeleteNote}
        />
      </main>
    </div>
  );
};

export default App;
