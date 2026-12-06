export interface HealthStatus {
  status: string;
  service: string;
  app_name: string;
  version: string;
  environment: string;
  llm_provider: string;
}

export interface DashboardSummary {
  slow_queries_count: number;
  flagged_migrations: number;
  active_lock_waits: number;
  peak_pool_utilization_pct: number;
  wal_lag_seconds: number;
  table_bloat_pct: number;
  pending_hitl_actions: number;
  executed_actions: number;
}

export interface SlowQueryRecord {
  id: string;
  fingerprint: string;
  table_name: string;
  sql_text: string;
  explain_plan: string;
  mean_exec_ms: number;
  calls: number;
  scan_type: string;
  recommended_index_sql: string;
  estimated_speedup_pct: number;
  safety_rating: string;
  rationale: string;
  status: string;
  created_at: string;
}

export interface MigrationCheck {
  id: string;
  migration_name: string;
  ddl_sql: string;
  risk_level: string;
  lock_impact: string;
  findings: string;
  safe_rewrite: string;
  status: string;
  created_at: string;
}

export interface LockSession {
  id: string;
  pid: number;
  blocked_by_pid: number | null;
  state: string;
  lock_mode: string;
  wait_seconds: number;
  target_relation: string;
  query_snippet: string;
  recommendation: string;
  status: string;
}

export interface ConnectionPoolMetric {
  id: string;
  pool_name: string;
  active_conns: number;
  idle_in_tx: number;
  max_conns: number;
  utilization_pct: number;
  saturation_status: string;
}

export interface BackupDrill {
  id: string;
  cluster_name: string;
  wal_lag_seconds: number;
  rpo_target_seconds: number;
  restore_drill_status: string;
  bloat_pct: number;
  projected_days_to_80pct: number;
  notes: string;
}

export interface MaintenanceAction {
  id: string;
  action_type: string;
  target_object: string;
  sql_command: string;
  risk_summary: string;
  status: string;
  approved_by: string | null;
}

export interface AuditLogEntry {
  id: string;
  sequence_num: number;
  actor: string;
  action: string;
  entity_type: string;
  entity_id: string;
  summary: string;
  entry_hash: string;
  created_at: string;
}

export interface AuditVerifyResult {
  valid: boolean;
  total_entries: number;
  latest_hash: string | null;
  broken_at_sequence: number | null;
}
