import type {
  AuditLogEntry,
  AuditVerifyResult,
  BackupDrill,
  ConnectionPoolMetric,
  DashboardSummary,
  HealthStatus,
  LockSession,
  MaintenanceAction,
  MigrationCheck,
  SlowQueryRecord,
} from '../types/dba';

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, {
    headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
    ...init,
  });
  if (!response.ok) {
    let detail = `Request failed (${response.status})`;
    try {
      const errBody = (await response.json()) as { detail?: string };
      if (errBody.detail) detail = errBody.detail;
    } catch {
      // keep generic error detail
    }
    throw new Error(detail);
  }
  return (await response.json()) as T;
}

export const dbaApi = {
  getHealth: () => requestJson<HealthStatus>('/api/v1/health'),
  getSummary: () => requestJson<DashboardSummary>('/api/v1/dashboard/summary'),
  listSlowQueries: () => requestJson<SlowQueryRecord[]>('/api/v1/query-tuning'),
  analyzeSlowQuery: (payload: {
    table_name: string;
    sql_text: string;
    explain_plan: string;
    mean_exec_ms: number;
    calls: number;
  }) =>
    requestJson<SlowQueryRecord>('/api/v1/query-tuning/analyze', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  acceptSlowQuery: (id: string) =>
    requestJson<SlowQueryRecord>(`/api/v1/query-tuning/${id}/accept`, { method: 'POST' }),
  listMigrations: () => requestJson<MigrationCheck[]>('/api/v1/migrations'),
  lintMigration: (payload: { migration_name: string; ddl_sql: string }) =>
    requestJson<MigrationCheck>('/api/v1/migrations/lint', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  listLocks: () => requestJson<LockSession[]>('/api/v1/diagnostics/locks'),
  listPools: () => requestJson<ConnectionPoolMetric[]>('/api/v1/diagnostics/pools'),
  listDrills: () => requestJson<BackupDrill[]>('/api/v1/reliability/drills'),
  listActions: () => requestJson<MaintenanceAction[]>('/api/v1/reliability/actions'),
  approveAction: (id: string, approved_by: string) =>
    requestJson<MaintenanceAction>(`/api/v1/reliability/actions/${id}/approve`, {
      method: 'POST',
      body: JSON.stringify({ approved_by }),
    }),
  executeAction: (id: string) =>
    requestJson<MaintenanceAction>(`/api/v1/reliability/actions/${id}/execute`, {
      method: 'POST',
    }),
  listAuditLogs: () => requestJson<AuditLogEntry[]>('/api/v1/audit'),
  verifyAuditChain: () => requestJson<AuditVerifyResult>('/api/v1/audit/verify'),
};
