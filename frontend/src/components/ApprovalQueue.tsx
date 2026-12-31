import React, { useState } from "react";
import type { ApprovalItem } from "../types";

export interface ApprovalQueueProps {
  approvals: ApprovalItem[];
  onDecide: (approvalId: string, decision: "approved" | "denied", reason?: string) => Promise<void>;
}

export const ApprovalQueue: React.FC<ApprovalQueueProps> = ({
  approvals,
  onDecide,
}) => {
  const [busyId, setBusyId] = useState<string | null>(null);
  const pending = approvals.filter((item) => item.status === "pending");

  const handleDecision = async (id: string, decision: "approved" | "denied") => {
    setBusyId(id);
    try {
      await onDecide(id, decision);
    } finally {
      setBusyId(null);
    }
  };

  return (
    <section aria-label="Approval Queue" className="panel">
      <h2>Approval Queue ({pending.length} pending)</h2>
      {pending.length === 0 ? (
        <p>No pending approvals.</p>
      ) : (
        <ul>
          {pending.map((item) => (
            <li key={item.id} data-testid={`approval-${item.id}`}>
              <div>
                <strong>{item.action}</strong> — <span>{item.risk_level} risk</span>
              </div>
              <div>Requested by: {item.requested_by}</div>
              <div>{item.reason}</div>
              <button
                type="button"
                disabled={busyId === item.id}
                onClick={() => void handleDecision(item.id, "approved")}
              >
                Approve
              </button>
              <button
                type="button"
                disabled={busyId === item.id}
                onClick={() => void handleDecision(item.id, "denied")}
              >
                Deny
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
};
