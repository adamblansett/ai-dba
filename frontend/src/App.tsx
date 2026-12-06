import { useCallback, useEffect, useState } from 'react';
import {
  Activity,
  Database,
  FileWarning,
  HardDrive,
  LayoutDashboard,
  Lock,
  ShieldCheck,
  Sparkles,
} from 'lucide-react';
import { dbaApi } from './api/client';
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
} from './types/dba';

type TabId = 'overview' | 'queries' | 'migrations' | 'diagnostics' | 'reliability' | 'audit';

const TABS: Array<{ id: TabId; label: string; icon: typeof LayoutDashboard }> = [
  { id: 'overview', label: 'Overview', icon: LayoutDashboard },
  { id: 'queries', label: 'Query Tuning', icon: Database },
  { id: 'migrations', label: 'Migration Lint', icon: FileWarning },
  { id: 'diagnostics', label: 'Locks & Pools', icon: Lock },
  { id: 'reliability', label: 'Reliability & HITL', icon: HardDrive },
  { id: 'audit', label: 'Audit Trail', icon: ShieldCheck },
];

export default function App() {
  const [activeTab, setActiveTab] = useState<TabId>('overview');
  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [offline, setOffline] = useState(false);
  const [summary, setSummary] = useState<DashboardSummary | null>(null);
  const [queries, setQueries] = useState<SlowQueryRecord[]>([]);
  const [migrations, setMigrations] = useState<MigrationCheck[]>([]);
  const [locks, setLocks] = useState<LockSession[]>([]);
  const [pools, setPools] = useState<ConnectionPoolMetric[]>([]);
  const [drills, setDrills] = useState<BackupDrill[]>([]);
  const [actions, setActions] = useState<MaintenanceAction[]>([]);
  const [auditLogs, setAuditLogs] = useState<AuditLogEntry[]>([]);
  const [auditVerify, setAuditVerify] = useState<AuditVerifyResult | null>(null);
  const [tableInput, setTableInput] = useState('invoices');
  const [sqlInput, setSqlInput] = useState(
    "SELECT id FROM invoices WHERE tenant_id = $1 AND status = 'open';",
  );
  const [migName, setMigName] = useState('20261206_idx_tenants.sql');
  const [ddlInput, setDdlInput] = useState(
    'CREATE INDEX idx_invoices_tenant ON invoices (tenant_id);',
  );
  const [approverInput, setApproverInput] = useState('Lead DBA');
  const [banner, setBanner] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const refreshAll = useCallback(async () => {
    try {
      const [sRes, qRes, mRes, lRes, pRes, dRes, aRes, audRes] = await Promise.all([
        dbaApi.getSummary(),
        dbaApi.listSlowQueries(),
        dbaApi.listMigrations(),
        dbaApi.listLocks(),
        dbaApi.listPools(),
        dbaApi.listDrills(),
        dbaApi.listActions(),
        dbaApi.listAuditLogs(),
      ]);
      setSummary(sRes);
      setQueries(qRes);
      setMigrations(mRes);
      setLocks(lRes);
      setPools(pRes);
      setDrills(dRes);
      setActions(aRes);
      setAuditLogs(audRes);
    } catch {
      // offline fallback handled by health probe
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    async function boot() {
      try {
        const h = await dbaApi.getHealth();
        if (!cancelled) {
          setHealth(h);
          setOffline(false);
          await refreshAll();
        }
      } catch {
        if (!cancelled) setOffline(true);
      }
    }
    void boot();
    return () => {
      cancelled = true;
    };
  }, [refreshAll]);

  async function handleAnalyzeQuery(e: React.FormEvent) {
    e.preventDefault();
    setErrorMsg(null);
    setBanner(null);
    try {
      const created = await dbaApi.analyzeSlowQuery({
        table_name: tableInput,
        sql_text: sqlInput,
        explain_plan: `Seq Scan on ${tableInput} (cost=0.00..14500.00 rows=62000)`,
        mean_exec_ms: 410.2,
        calls: 850,
      });
      setBanner(`Generated safe index plan: ${created.recommended_index_sql}`);
      await refreshAll();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Query analysis failed');
    }
  }

  async function handleLintMigration(e: React.FormEvent) {
    e.preventDefault();
    setErrorMsg(null);
    setBanner(null);
    try {
      const checked = await dbaApi.lintMigration({ migration_name: migName, ddl_sql: ddlInput });
      setBanner(`Linted ${checked.migration_name}: risk=${checked.risk_level}`);
      await refreshAll();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Migration lint failed');
    }
  }

  async function handleApproveAction(id: string) {
    setErrorMsg(null);
    setBanner(null);
    try {
      await dbaApi.approveAction(id, approverInput);
      setBanner('HITL approval recorded; action is now unlocked for execution.');
      await refreshAll();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Approval failed');
    }
  }

  async function handleExecuteAction(id: string) {
    setErrorMsg(null);
    setBanner(null);
    try {
      await dbaApi.executeAction(id);
      setBanner('Maintenance command executed and logged to hash-chained audit trail.');
      await refreshAll();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Execution blocked');
    }
  }

  async function handleVerifyAudit() {
    setErrorMsg(null);
    try {
      const res = await dbaApi.verifyAuditChain();
      setAuditVerify(res);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Audit verification failed');
    }
  }

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-4 px-6 py-4">
          <div>
            <p className="text-xs font-semibold uppercase tracking-wider text-indigo-600">
              Phase 3 — Self-Hosted AI Database Operations Workbench
            </p>
            <h1 className="mt-0.5 text-2xl font-bold tracking-tight text-slate-900">
              AI Database Administrator
            </h1>
          </div>
          <div className="flex items-center gap-2 rounded-full border border-slate-200 bg-slate-50 px-3.5 py-1.5 text-xs font-medium">
            <Activity
              className={`h-3.5 w-3.5 ${
                health?.status === 'ok'
                  ? 'text-emerald-600'
                  : offline
                  ? 'text-amber-600'
                  : 'text-slate-400'
              }`}
            />
            <span>
              {health?.status === 'ok'
                ? `API Healthy (${health.llm_provider})`
                : offline
                ? 'Offline Preview Mode'
                : 'Connecting...'}
            </span>
          </div>
        </div>
        <nav className="mx-auto flex max-w-6xl gap-1 overflow-x-auto px-6">
          {TABS.map((tab) => {
            const Icon = tab.icon;
            const active = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                onClick={() => setActiveTab(tab.id)}
                className={`flex items-center gap-1.5 border-b-2 px-3 py-2.5 text-xs font-medium transition-colors ${
                  active
                    ? 'border-indigo-600 text-indigo-700'
                    : 'border-transparent text-slate-600 hover:text-slate-900'
                }`}
              >
                <Icon className="h-3.5 w-3.5" />
                {tab.label}
              </button>
            );
          })}
        </nav>
      </header>

      <main className="mx-auto max-w-6xl space-y-6 px-6 py-6">
        {banner && (
          <div className="rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-2.5 text-xs text-emerald-900">
            {banner}
          </div>
        )}
        {errorMsg && (
          <div className="rounded-lg border border-rose-200 bg-rose-50 px-4 py-2.5 text-xs text-rose-900">
            {errorMsg}
          </div>
        )}

        {activeTab === 'overview' && (
          <section className="space-y-6">
            <div className="grid gap-4 sm:grid-cols-4">
              <div className="rounded-xl border border-slate-200 bg-white p-4">
                <p className="text-xs text-slate-500">Slow Queries Profiled</p>
                <p className="mt-1 text-2xl font-bold">{summary?.slow_queries_count ?? 0}</p>
              </div>
              <div className="rounded-xl border border-slate-200 bg-white p-4">
                <p className="text-xs text-slate-500">Flagged DDL Migrations</p>
                <p className="mt-1 text-2xl font-bold text-amber-600">
                  {summary?.flagged_migrations ?? 0}
                </p>
              </div>
              <div className="rounded-xl border border-slate-200 bg-white p-4">
                <p className="text-xs text-slate-500">Peak Pool Utilization</p>
                <p className="mt-1 text-2xl font-bold">
                  {summary?.peak_pool_utilization_pct ?? 0}%
                </p>
              </div>
              <div className="rounded-xl border border-slate-200 bg-white p-4">
                <p className="text-xs text-slate-500">Pending HITL Approvals</p>
                <p className="mt-1 text-2xl font-bold text-indigo-600">
                  {summary?.pending_hitl_actions ?? 0}
                </p>
              </div>
            </div>

            <div className="rounded-xl border border-slate-200 bg-white p-5">
              <h2 className="flex items-center gap-2 text-sm font-semibold">
                <Sparkles className="h-4 w-4 text-indigo-600" />
                Reliability & Guardrails Snapshot
              </h2>
              <p className="mt-1 text-xs text-slate-600">
                WAL Replication Lag: {summary?.wal_lag_seconds ?? 0}s · Peak Table Bloat:{' '}
                {summary?.table_bloat_pct ?? 0}% · Active Lock Sessions:{' '}
                {summary?.active_lock_waits ?? 0} · Mutating DBA commands require explicit HITL
                approval before execution (enforced via HTTP 409 conflict gate).
              </p>
            </div>
          </section>
        )}

        {activeTab === 'queries' && (
          <section className="space-y-4">
            <form
              onSubmit={(e) => void handleAnalyzeQuery(e)}
              className="grid gap-3 rounded-xl border border-slate-200 bg-white p-4 sm:grid-cols-3"
            >
              <input
                aria-label="Target table"
                value={tableInput}
                onChange={(e) => setTableInput(e.target.value)}
                className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs"
              />
              <input
                aria-label="Slow SQL query"
                value={sqlInput}
                onChange={(e) => setSqlInput(e.target.value)}
                className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs sm:col-span-2"
              />
              <button
                type="submit"
                className="rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-700"
              >
                Analyze EXPLAIN & Recommend Index
              </button>
            </form>
            <div className="space-y-3">
              {queries.map((q) => (
                <article key={q.id} className="rounded-xl border border-slate-200 bg-white p-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-xs font-semibold">
                      {q.table_name} · {q.mean_exec_ms} ms ({q.scan_type})
                    </span>
                    <span className="rounded-full bg-indigo-50 px-2.5 py-0.5 text-xs font-medium text-indigo-700">
                      ~{q.estimated_speedup_pct}% faster · {q.status}
                    </span>
                  </div>
                  <pre className="mt-2 overflow-x-auto rounded bg-slate-900 p-2.5 text-xs text-emerald-300">
                    {q.recommended_index_sql}
                  </pre>
                  <p className="mt-2 text-xs text-slate-600">{q.rationale}</p>
                </article>
              ))}
            </div>
          </section>
        )}

        {activeTab === 'migrations' && (
          <section className="space-y-4">
            <form
              onSubmit={(e) => void handleLintMigration(e)}
              className="space-y-2 rounded-xl border border-slate-200 bg-white p-4"
            >
              <div className="grid gap-2 sm:grid-cols-3">
                <input
                  aria-label="Migration filename"
                  value={migName}
                  onChange={(e) => setMigName(e.target.value)}
                  className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs"
                />
                <input
                  aria-label="DDL statement"
                  value={ddlInput}
                  onChange={(e) => setDdlInput(e.target.value)}
                  className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs sm:col-span-2"
                />
              </div>
              <button
                type="submit"
                className="rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-700"
              >
                Run Static DDL Lock Linter
              </button>
            </form>
            {migrations.map((m) => (
              <article key={m.id} className="rounded-xl border border-slate-200 bg-white p-4">
                <div className="flex items-center justify-between">
                  <h3 className="text-xs font-semibold">{m.migration_name}</h3>
                  <span className="rounded-full bg-amber-50 px-2 py-0.5 text-xs font-medium text-amber-800">
                    {m.risk_level} · {m.lock_impact}
                  </span>
                </div>
                <p className="mt-1.5 text-xs text-slate-600">{m.findings}</p>
                <pre className="mt-2 overflow-x-auto rounded bg-slate-900 p-2 text-xs text-sky-300">
                  {m.safe_rewrite}
                </pre>
              </article>
            ))}
          </section>
        )}

        {activeTab === 'diagnostics' && (
          <section className="grid gap-4 lg:grid-cols-2">
            <div className="space-y-3 rounded-xl border border-slate-200 bg-white p-4">
              <h2 className="text-sm font-semibold">Lock Blocking Tree & Idle Sessions</h2>
              {locks.map((l) => (
                <div key={l.id} className="rounded-lg border border-slate-100 bg-slate-50 p-3 text-xs">
                  <p className="font-semibold">
                    PID {l.pid} ({l.state}) · Wait {l.wait_seconds}s
                  </p>
                  <p className="mt-1 text-slate-600">{l.query_snippet}</p>
                  <p className="mt-1 text-indigo-700">{l.recommendation}</p>
                </div>
              ))}
            </div>
            <div className="space-y-3 rounded-xl border border-slate-200 bg-white p-4">
              <h2 className="text-sm font-semibold">Connection Pool Saturation</h2>
              {pools.map((p) => (
                <div key={p.id} className="rounded-lg border border-slate-100 bg-slate-50 p-3 text-xs">
                  <div className="flex justify-between font-semibold">
                    <span>{p.pool_name}</span>
                    <span>{p.utilization_pct}% ({p.saturation_status})</span>
                  </div>
                  <p className="mt-1 text-slate-600">
                    Active: {p.active_conns}/{p.max_conns} · Idle in TX: {p.idle_in_tx}
                  </p>
                </div>
              ))}
            </div>
          </section>
        )}

        {activeTab === 'reliability' && (
          <section className="space-y-4">
            <div className="rounded-xl border border-slate-200 bg-white p-4">
              <h2 className="text-sm font-semibold">Backup Drills & Bloat Projections</h2>
              <div className="mt-3 space-y-2">
                {drills.map((d) => (
                  <div key={d.id} className="rounded-lg border border-slate-100 bg-slate-50 p-3 text-xs">
                    <p className="font-semibold">
                      {d.cluster_name} · Drill {d.restore_drill_status} · WAL lag {d.wal_lag_seconds}s
                    </p>
                    <p className="mt-1 text-slate-600">
                      Bloat: {d.bloat_pct}% ({d.projected_days_to_80pct}d to 80%) · {d.notes}
                    </p>
                  </div>
                ))}
              </div>
            </div>
            <div className="rounded-xl border border-slate-200 bg-white p-4 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h2 className="text-sm font-semibold">HITL Maintenance Execution Gate</h2>
                <input
                  aria-label="Approver name"
                  value={approverInput}
                  onChange={(e) => setApproverInput(e.target.value)}
                  className="rounded border border-slate-300 px-2.5 py-1 text-xs"
                />
              </div>
              {actions.map((a) => (
                <div key={a.id} className="rounded-lg border border-slate-200 p-3 text-xs">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-semibold">
                      {a.action_type} · {a.target_object}
                    </span>
                    <span className="rounded bg-slate-100 px-2 py-0.5 font-medium">{a.status}</span>
                  </div>
                  <p className="mt-1 text-slate-600">{a.risk_summary}</p>
                  <div className="mt-2 flex gap-2">
                    <button
                      type="button"
                      onClick={() => void handleApproveAction(a.id)}
                      className="rounded bg-slate-800 px-2.5 py-1 text-xs text-white"
                    >
                      Approve
                    </button>
                    <button
                      type="button"
                      onClick={() => void handleExecuteAction(a.id)}
                      className="rounded bg-indigo-600 px-2.5 py-1 text-xs text-white"
                    >
                      Execute
                    </button>
                  </div>
                </div>
              ))}
            </div>
          </section>
        )}

        {activeTab === 'audit' && (
          <section className="space-y-3 rounded-xl border border-slate-200 bg-white p-4">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold">SHA-256 Hash-Chained Audit Log</h2>
              <button
                type="button"
                onClick={() => void handleVerifyAudit()}
                className="rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-medium text-white"
              >
                Verify Hash Chain
              </button>
            </div>
            {auditVerify && (
              <p className="text-xs text-emerald-700">
                Chain valid: {String(auditVerify.valid)} · Entries: {auditVerify.total_entries}
              </p>
            )}
            <div className="space-y-2">
              {auditLogs.map((log) => (
                <div key={log.id} className="rounded border border-slate-100 bg-slate-50 p-2.5 text-xs">
                  <p className="font-semibold">
                    #{log.sequence_num} {log.action} ({log.actor})
                  </p>
                  <p className="text-slate-600">{log.summary}</p>
                </div>
              ))}
            </div>
          </section>
        )}
      </main>
    </div>
  );
}
