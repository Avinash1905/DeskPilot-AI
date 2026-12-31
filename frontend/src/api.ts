import type {
  AgentTask,
  ApprovalItem,
  AuditEvent,
  CommandRequest,
  CommandResult,
  HealthResponse,
  NoteItem,
  Workflow,
  WorkflowRun,
  WorkflowStep,
} from "./types";

const DEFAULT_BASE_URL =
  (typeof import.meta !== "undefined" &&
    (import.meta as unknown as { env?: Record<string, string> }).env?.VITE_API_URL) ||
  "http://127.0.0.1:8000";

export class ApiError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

export class DeskPilotApiClient {
  private readonly baseUrl: string;
  private readonly prefix = "/api/v1";

  constructor(baseUrl: string = DEFAULT_BASE_URL) {
    this.baseUrl = baseUrl.replace(/\/+$/, "");
  }

  private async request<T>(
    path: string,
    init: RequestInit = {},
    prefixed = true,
  ): Promise<T> {
    const url = `${this.baseUrl}${prefixed ? this.prefix : ""}${path}`;
    const response = await fetch(url, {
      ...init,
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json",
        ...(init.headers ?? {}),
      },
    });

    if (!response.ok) {
      let detail = `Request failed (${response.status})`;
      try {
        const body = (await response.json()) as { detail?: string; message?: string };
        detail = body.detail || body.message || detail;
      } catch {
        // Keep generic message when body is non-JSON.
      }
      throw new ApiError(response.status, detail);
    }

    if (response.status === 204) {
      return undefined as T;
    }
    return (await response.json()) as T;
  }

  health(): Promise<HealthResponse> {
    return this.request<HealthResponse>("/health", { method: "GET" }, false);
  }

  runCommand(payload: CommandRequest): Promise<CommandResult> {
    return this.request<CommandResult>("/commands", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  }

  listCommands(): Promise<CommandResult[]> {
    return this.request<CommandResult[]>("/commands");
  }

  listTasks(): Promise<AgentTask[]> {
    return this.request<AgentTask[]>("/tasks");
  }

  createTask(goal: string, maxSteps = 8): Promise<AgentTask> {
    return this.request<AgentTask>("/tasks", {
      method: "POST",
      body: JSON.stringify({ goal, max_steps: maxSteps }),
    });
  }

  cancelTask(taskId: string): Promise<AgentTask> {
    return this.request<AgentTask>(`/tasks/${encodeURIComponent(taskId)}/cancel`, {
      method: "POST",
    });
  }

  listWorkflows(): Promise<Workflow[]> {
    return this.request<Workflow[]>("/workflows");
  }

  createWorkflow(name: string, description: string, steps: WorkflowStep[]): Promise<Workflow> {
    return this.request<Workflow>("/workflows", {
      method: "POST",
      body: JSON.stringify({ name, description, steps }),
    });
  }

  runWorkflow(workflowId: string): Promise<WorkflowRun> {
    return this.request<WorkflowRun>(`/workflows/${encodeURIComponent(workflowId)}/run`, {
      method: "POST",
    });
  }

  listApprovals(status?: string): Promise<ApprovalItem[]> {
    const query = status ? `?status=${encodeURIComponent(status)}` : "";
    return this.request<ApprovalItem[]>(`/approvals${query}`);
  }

  decideApproval(
    approvalId: string,
    decision: "approved" | "denied",
    reason = "",
  ): Promise<ApprovalItem> {
    return this.request<ApprovalItem>(
      `/approvals/${encodeURIComponent(approvalId)}/decide`,
      {
        method: "POST",
        body: JSON.stringify({ decision, reason, reviewer: "ui-user" }),
      },
    );
  }

  listAudit(limit = 50): Promise<AuditEvent[]> {
    return this.request<AuditEvent[]>(`/audit?limit=${limit}`);
  }

  listNotes(): Promise<NoteItem[]> {
    return this.request<NoteItem[]>("/notes");
  }

  createNote(title: string, content: string, tags: string[] = []): Promise<NoteItem> {
    return this.request<NoteItem>("/notes", {
      method: "POST",
      body: JSON.stringify({ title, content, tags }),
    });
  }

  deleteNote(noteId: string): Promise<void> {
    return this.request<void>(`/notes/${encodeURIComponent(noteId)}`, {
      method: "DELETE",
    });
  }
}

export const api = new DeskPilotApiClient();
