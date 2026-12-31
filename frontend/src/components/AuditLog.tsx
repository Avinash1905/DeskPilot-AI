import React, { useMemo, useState } from "react";
import type { AuditEvent } from "../types";

export interface AuditLogProps {
  events: AuditEvent[];
}

export const AuditLog: React.FC<AuditLogProps> = ({ events }) => {
  const [riskFilter, setRiskFilter] = useState<string>("all");

  const filtered = useMemo(() => {
    if (riskFilter === "all") return events;
    return events.filter((ev) => ev.risk_level === riskFilter);
  }, [events, riskFilter]);

  return (
    <section aria-label="Safety Audit Log" className="panel">
      <h2>Safety Audit Log</h2>
      <label htmlFor="audit-risk-filter">Filter by risk:</label>
      <select
        id="audit-risk-filter"
        value={riskFilter}
        onChange={(e) => setRiskFilter(e.target.value)}
      >
        <option value="all">All</option>
        <option value="low">Low</option>
        <option value="medium">Medium</option>
        <option value="high">High</option>
        <option value="critical">Critical</option>
      </select>

      {filtered.length === 0 ? (
        <p>No audit events match the current filter.</p>
      ) : (
        <table>
          <thead>
            <tr>
              <th>Action</th>
              <th>Actor</th>
              <th>Risk</th>
              <th>Outcome</th>
            </tr>
          </thead>
          <tbody>
            {filtered.map((ev) => (
              <tr key={ev.id}>
                <td>{ev.action}</td>
                <td>{ev.actor}</td>
                <td>{ev.risk_level}</td>
                <td>{ev.outcome}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
};
