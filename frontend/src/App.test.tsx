import "@testing-library/jest-dom";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { App } from "./App";
import type { DeskPilotApiClient } from "./api";
import type { ApprovalItem, AuditEvent, CommandResult } from "./types";

function makeMockClient(overrides: Partial<DeskPilotApiClient> = {}): DeskPilotApiClient {
  const sampleCommand: CommandResult = {
    id: "cmd_1",
    text: "create note standup",
    intent: "manage_notes",
    plan: ["Extract note title and body", "Store note in workspace"],
    risk_level: "low",
    status: "completed",
    requires_approval: false,
    output: "Completed intent 'manage_notes' (2 steps).",
    created_at: 1700000000,
  };

  const sampleApproval: ApprovalItem = {
    id: "apr_1",
    action: "delete old cache files",
    risk_level: "high",
    status: "pending",
    requested_by: "agent",
    reason: "Automatic gate for destructive op",
    created_at: 1700000001,
  };

  const sampleAudit: AuditEvent[] = [
    {
      id: "aud_1",
      timestamp: 1700000002,
      action: "command.execute",
      actor: "local-user",
      target: "cmd_1",
      risk_level: "low",
      outcome: "allowed",
      details: {},
    },
    {
      id: "aud_2",
      timestamp: 1700000003,
      action: "command.blocked",
      actor: "local-user",
      target: "sudo rm -rf /",
      risk_level: "critical",
      outcome: "blocked",
      details: {},
    },
  ];

  return {
    health: vi.fn().mockResolvedValue({ status: "ok", service: "deskpilot-api", version: "0.1.0" }),
    runCommand: vi.fn().mockResolvedValue(sampleCommand),
    listCommands: vi.fn().mockResolvedValue([sampleCommand]),
    listTasks: vi.fn().mockResolvedValue([]),
    createTask: vi.fn().mockResolvedValue({
      id: "tsk_1",
      goal: "summarize notes",
      status: "queued",
      steps_completed: 0,
      max_steps: 8,
      token_budget: 8000,
      tokens_used: 0,
      trace: [],
      created_at: 1700000000,
      updated_at: 1700000000,
    }),
    cancelTask: vi.fn().mockResolvedValue({}),
    listWorkflows: vi.fn().mockResolvedValue([]),
    createWorkflow: vi.fn().mockResolvedValue({}),
    runWorkflow: vi.fn().mockResolvedValue({}),
    listApprovals: vi.fn().mockResolvedValue([sampleApproval]),
    decideApproval: vi.fn().mockResolvedValue({ ...sampleApproval, status: "approved" }),
    listAudit: vi.fn().mockResolvedValue(sampleAudit),
    listNotes: vi.fn().mockResolvedValue([]),
    createNote: vi.fn().mockResolvedValue({}),
    deleteNote: vi.fn().mockResolvedValue(undefined),
    ...overrides,
  } as unknown as DeskPilotApiClient;
}

describe("DeskPilot-AI App", () => {
  it("loads and renders connected dashboard panels", async () => {
    const client = makeMockClient();
    render(<App client={client} />);

    expect(screen.getByRole("heading", { name: "DeskPilot-AI" })).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.getByTestId("connection-status")).toHaveTextContent("Connected");
    });
    expect(screen.getByText("delete old cache files")).toBeInTheDocument();
  });

  it("submits commands from the command palette", async () => {
    const client = makeMockClient();
    render(<App client={client} />);

    await waitFor(() => {
      expect(screen.getByTestId("connection-status")).toHaveTextContent("Connected");
    });

    fireEvent.change(screen.getByLabelText("Command"), {
      target: { value: "create note standup" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Run Command" }));

    await waitFor(() => {
      expect(client.runCommand).toHaveBeenCalledWith({
        text: "create note standup",
        dry_run: false,
      });
      expect(screen.getByTestId("command-result")).toHaveTextContent("manage_notes");
    });
  });

  it("handles approval decision actions", async () => {
    const client = makeMockClient();
    render(<App client={client} />);

    await waitFor(() => {
      expect(screen.getByTestId("approval-apr_1")).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: "Approve" }));
    await waitFor(() => {
      expect(client.decideApproval).toHaveBeenCalledWith("apr_1", "approved", "");
    });
  });

  it("filters audit log events by risk level", async () => {
    const client = makeMockClient();
    render(<App client={client} />);

    await waitFor(() => {
      expect(screen.getByText("command.blocked")).toBeInTheDocument();
    });

    fireEvent.change(screen.getByLabelText("Filter by risk:"), {
      target: { value: "critical" },
    });

    expect(screen.getByText("command.blocked")).toBeInTheDocument();
    expect(screen.queryByText("command.execute")).not.toBeInTheDocument();
  });

  it("shows disconnected banner when initial API fetch fails", async () => {
    const client = makeMockClient({
      listCommands: vi.fn().mockRejectedValue(new Error("Network unreachable")),
    });
    render(<App client={client} />);

    await waitFor(() => {
      expect(screen.getByTestId("connection-status")).toHaveTextContent("Disconnected");
      expect(screen.getByRole("alert")).toHaveTextContent("Network unreachable");
    });
  });
});
