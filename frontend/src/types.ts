export type RiskLevel = "low" | "medium" | "high" | "critical";

export type TaskStatus =
  | "queued"
  | "running"
  | "waiting_approval"
  | "completed"
  | "failed"
  | "cancelled";

export type ApprovalStatus = "pending" | "approved" | "denied";

export interface CommandRequest {
  text: string;
  dry_run?: boolean;
  actor?: string;
  context?: Record<string, unknown>;
}

export interface CommandResult {
  id: string;
  text: string;
  intent: string;
  plan: string[];
  risk_level: RiskLevel;
  status: TaskStatus;
  requires_approval: boolean;
  approval_id?: string | null;
  output: string;
  created_at: number;
}

export interface TaskTraceEntry {
  step: number;
  thought: string;
  status: string;
  timestamp: number;
}

export interface AgentTask {
  id: string;
  goal: string;
  status: TaskStatus;
  steps_completed: number;
  max_steps: number;
  token_budget: number;
  tokens_used: number;
  trace: TaskTraceEntry[];
  result?: string | null;
  error?: string | null;
  created_at: number;
  updated_at: number;
}

export interface WorkflowStep {
  id: string;
  action: string;
  depends_on: string[];
  params?: Record<string, unknown>;
}

export interface Workflow {
  id: string;
  name: string;
  description: string;
  steps: WorkflowStep[];
  execution_order: string[];
  created_at: number;
}

export interface WorkflowRun {
  id: string;
  workflow_id: string;
  status: string;
  executed_steps: string[];
  started_at: number;
  finished_at: number;
}

export interface ApprovalItem {
  id: string;
  action: string;
  risk_level: RiskLevel;
  status: ApprovalStatus;
  requested_by: string;
  command_id?: string | null;
  reviewer?: string | null;
  reason: string;
  created_at: number;
  decided_at?: number | null;
}

export interface AuditEvent {
  id: string;
  timestamp: number;
  action: string;
  actor: string;
  target: string;
  risk_level: RiskLevel;
  outcome: string;
  details: Record<string, unknown>;
}

export interface NoteItem {
  id: string;
  title: string;
  content: string;
  tags: string[];
  created_at: number;
  updated_at: number;
}

export interface HealthResponse {
  status: string;
  service: string;
  version: string;
}
