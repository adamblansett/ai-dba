import { expect, test, type Page, type Route } from '@playwright/test';

interface MockState {
  queries: Array<Record<string, unknown>>;
  migrations: Array<Record<string, unknown>>;
  actions: Array<{
    id: string;
    action_type: string;
    target_object: string;
    sql_command: string;
    risk_summary: string;
    status: string;
    approved_by: string | null;
  }>;
  auditLogs: Array<Record<string, unknown>>;
}

function createInitialState(): MockState {
  return {
    queries: [
      {
        id: 'q-orders-1',
        fingerprint: 'q_orders_tenant_status',
        table_name: 'orders',
        sql_text: "SELECT id, total_cents FROM orders WHERE tenant_id = $1 AND status = 'pending';",
        explain_plan: 'Seq Scan on orders (cost=0.00..18420.50 rows=92400 width=48)',
        mean_exec_ms: 842.4,
        calls: 14200,
        scan_type: 'Seq Scan',
        recommended_index_sql:
          'CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_orders_tenant_status ON orders (tenant_id, status);',
        estimated_speedup_pct: 86,
        safety_rating: 'non_destructive',
        rationale: '[mock] Sequential scan filters 92k rows without composite index.',
        status: 'recommended',
        created_at: '2026-12-27T00:00:00Z',
      },
    ],
    migrations: [
      {
        id: 'mig-1',
        migration_name: '20261206_add_invoices_idx.sql',
        ddl_sql: 'CREATE INDEX idx_invoices_customer_id ON invoices (customer_id);',
        risk_level: 'high',
        lock_impact: 'SHARE (blocks INSERT/UPDATE/DELETE)',
        findings: 'CREATE INDEX without CONCURRENTLY blocks writes for duration of build.',
        safe_rewrite: 'CREATE INDEX CONCURRENTLY idx_invoices_customer_id ON invoices (customer_id);',
        status: 'flagged',
        created_at: '2026-12-27T00:00:00Z',
      },
    ],
    actions: [
      {
        id: 'act-term-47988',
        action_type: 'pg_terminate_backend',
        target_object: 'pid:47988 (orders blocker)',
        sql_command: 'SELECT pg_terminate_backend(47988);',
        risk_summary: 'Terminates active holding session; rolls back uncommitted transaction.',
        status: 'pending_approval',
        approved_by: null,
      },
    ],
    auditLogs: [
      {
        id: 'aud-1',
        sequence_num: 1,
        actor: 'ai-dba-bootstrap',
        action: 'cluster_snapshot_seeded',
        entity_type: 'backup_drill',
        entity_id: 'drill-1',
        summary: 'Initialized baseline query, lock, pool, and WAL reliability telemetry.',
        entry_hash: 'a'.repeat(64),
        created_at: '2026-12-27T00:00:00Z',
      },
      {
        id: 'aud-2',
        sequence_num: 2,
        actor: 'celery-beat:slow_query_explain_sweep',
        action: 'worker_slow_query_explain_sweep',
        entity_type: 'worker_sweep',
        entity_id: 'slow_query_explain_sweep',
        summary: 'Scanned 2 queries: 2 EXPLAIN regressions, 2 pending index recommendations.',
        entry_hash: 'b'.repeat(64),
        created_at: '2026-12-27T00:05:00Z',
      },
    ],
  };
}

async function mockDbaApi(page: Page, state: MockState): Promise<void> {
  const json = (route: Route, body: unknown, status = 200) =>
    route.fulfill({
      status,
      contentType: 'application/json',
      body: JSON.stringify(body),
    });

  await page.route('**/api/v1/**', async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    const path = url.pathname;
    const method = req.method();

    if (path === '/api/v1/health' && method === 'GET') {
      return json(route, {
        status: 'ok',
        service: 'ai-dba',
        app_name: 'AI Database Administrator',
        version: '1.2.0',
        environment: 'test',
        llm_provider: 'mock',
      });
    }

    if (path === '/api/v1/dashboard/summary' && method === 'GET') {
      const pendingHitl = state.actions.filter((a) => a.status === 'pending_approval').length;
      const executed = state.actions.filter((a) => a.status === 'executed').length;
      return json(route, {
        slow_queries_count: state.queries.length,
        flagged_migrations: state.migrations.filter((m) => m.status === 'flagged').length,
        active_lock_waits: 2,
        peak_pool_utilization_pct: 88.0,
        wal_lag_seconds: 0.8,
        table_bloat_pct: 31.4,
        pending_hitl_actions: pendingHitl,
        executed_actions: executed,
      });
    }

    if (path === '/api/v1/query-tuning' && method === 'GET') {
      return json(route, state.queries);
    }

    if (path === '/api/v1/query-tuning/analyze' && method === 'POST') {
      const body = req.postDataJSON() as { table_name: string; sql_text: string };
      const created = {
        id: `q-${state.queries.length + 1}`,
        fingerprint: 'fp_payments_acct',
        table_name: body.table_name,
        sql_text: body.sql_text,
        explain_plan: `Seq Scan on ${body.table_name} (cost=0.00..14500.00 rows=62000)`,
        mean_exec_ms: 410.2,
        calls: 850,
        scan_type: 'Seq Scan',
        recommended_index_sql: `CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_${body.table_name}_tenant_id_status ON ${body.table_name} (tenant_id, status);`,
        estimated_speedup_pct: 78,
        safety_rating: 'non_destructive',
        rationale: '[mock] Composite B-tree index eliminates sequential scan.',
        status: 'recommended',
        created_at: '2026-12-27T01:00:00Z',
      };
      state.queries = [created, ...state.queries];
      return json(route, created, 201);
    }

    if (path === '/api/v1/migrations' && method === 'GET') {
      return json(route, state.migrations);
    }

    if (path === '/api/v1/migrations/lint' && method === 'POST') {
      const body = req.postDataJSON() as { migration_name: string; ddl_sql: string };
      const created = {
        id: `mig-${state.migrations.length + 1}`,
        migration_name: body.migration_name,
        ddl_sql: body.ddl_sql,
        risk_level: 'high',
        lock_impact: 'SHARE (blocks INSERT/UPDATE/DELETE)',
        findings: 'CREATE INDEX without CONCURRENTLY blocks writes for duration of build.',
        safe_rewrite: body.ddl_sql.replace(/CREATE\s+INDEX/i, 'CREATE INDEX CONCURRENTLY'),
        status: 'flagged',
        created_at: '2026-12-27T01:05:00Z',
      };
      state.migrations = [created, ...state.migrations];
      return json(route, created, 201);
    }

    if (path === '/api/v1/diagnostics/locks' && method === 'GET') {
      return json(route, [
        {
          id: 'lock-1',
          pid: 47988,
          blocked_by_pid: null,
          state: 'idle in transaction',
          lock_mode: 'AccessShareLock',
          wait_seconds: 128.2,
          target_relation: 'orders',
          query_snippet: "BEGIN; SELECT * FROM orders WHERE tenant_id = 'acme' FOR UPDATE;",
          recommendation: 'Rollback stale transaction or terminate PID 47988 via HITL gate.',
          status: 'blocking',
        },
      ]);
    }

    if (path === '/api/v1/diagnostics/pools' && method === 'GET') {
      return json(route, [
        {
          id: 'pool-1',
          pool_name: 'pgbouncer_primary_rw',
          active_conns: 176,
          idle_in_tx: 14,
          max_conns: 200,
          utilization_pct: 88.0,
          saturation_status: 'warning',
        },
      ]);
    }

    if (path === '/api/v1/reliability/drills' && method === 'GET') {
      return json(route, [
        {
          id: 'drill-1',
          cluster_name: 'prod-pg16-us-east-1',
          wal_lag_seconds: 0.8,
          rpo_target_seconds: 30,
          restore_drill_status: 'passed',
          bloat_pct: 31.4,
          projected_days_to_80pct: 42,
          notes: 'Latest automated basebackup + WAL PITR drill completed in 4m12s.',
        },
      ]);
    }

    if (path === '/api/v1/reliability/actions' && method === 'GET') {
      return json(route, state.actions);
    }

    const approveMatch = path.match(/^\/api\/v1\/reliability\/actions\/([^/]+)\/approve$/);
    if (approveMatch && method === 'POST') {
      const action = state.actions.find((a) => a.id === approveMatch[1]);
      if (!action) return json(route, { detail: 'Not found' }, 404);
      const body = req.postDataJSON() as { approved_by: string };
      action.status = 'approved';
      action.approved_by = body.approved_by;
      return json(route, action);
    }

    const executeMatch = path.match(/^\/api\/v1\/reliability\/actions\/([^/]+)\/execute$/);
    if (executeMatch && method === 'POST') {
      const action = state.actions.find((a) => a.id === executeMatch[1]);
      if (!action) return json(route, { detail: 'Not found' }, 404);
      if (action.status !== 'approved' || !action.approved_by) {
        return json(
          route,
          {
            detail: `HITL DBA approval required before executing mutating maintenance command '${action.action_type}' on '${action.target_object}'.`,
          },
          409,
        );
      }
      action.status = 'executed';
      return json(route, action);
    }

    if (path === '/api/v1/audit' && method === 'GET') {
      return json(route, state.auditLogs);
    }

    if (path === '/api/v1/audit/verify' && method === 'GET') {
      return json(route, {
        valid: true,
        total_entries: state.auditLogs.length,
        latest_hash: 'b'.repeat(64),
        broken_at_sequence: null,
      });
    }

    return json(route, { detail: `Unhandled route: ${method} ${path}` }, 404);
  });
}

test.describe('AI Database Administrator E2E Workbench', () => {
  test('renders DBA dashboard KPIs, health status, and reliability snapshot', async ({ page }) => {
    await mockDbaApi(page, createInitialState());
    await page.goto('/');

    await expect(page.getByRole('heading', { name: 'AI Database Administrator' })).toBeVisible();
    await expect(page.getByText('API Healthy (mock)')).toBeVisible();
    await expect(page.getByText('Slow Queries Profiled')).toBeVisible();
    await expect(page.getByText('Flagged DDL Migrations')).toBeVisible();
    await expect(page.getByText('88%')).toBeVisible();
    await expect(page.getByText('WAL Replication Lag: 0.8s')).toBeVisible();
    await expect(page.getByText(/Peak Table Bloat: 31\.4%/)).toBeVisible();
  });

  test('runs EXPLAIN index advisor and static DDL lock-risk linter', async ({ page }) => {
    await mockDbaApi(page, createInitialState());
    await page.goto('/');

    await page.getByRole('button', { name: /Query Tuning/i }).click();
    await page.getByLabel('Target table').fill('payments');
    await page
      .getByLabel('Slow SQL query')
      .fill("SELECT id FROM payments WHERE tenant_id = $1 AND status = 'settled';");
    await page.getByRole('button', { name: /Analyze EXPLAIN & Recommend Index/i }).click();

    await expect(
      page.getByText(/Generated safe index plan: CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_payments_tenant_id_status/i),
    ).toBeVisible();

    await page.getByRole('button', { name: /Migration Lint/i }).click();
    await page.getByLabel('Migration filename').fill('20261227_add_payments_idx.sql');
    await page
      .getByLabel('DDL statement')
      .fill('CREATE INDEX idx_payments_tenant ON payments (tenant_id);');
    await page.getByRole('button', { name: /Run Static DDL Lock Linter/i }).click();

    await expect(page.getByText(/Linted 20261227_add_payments_idx\.sql: risk=high/i)).toBeVisible();
    await expect(
      page.getByText('CREATE INDEX CONCURRENTLY idx_payments_tenant ON payments (tenant_id);'),
    ).toBeVisible();
  });

  test('enforces HTTP 409 HITL gate before permitting maintenance action execution', async ({
    page,
  }) => {
    await mockDbaApi(page, createInitialState());
    await page.goto('/');

    await page.getByRole('button', { name: /Reliability & HITL/i }).click();
    await expect(page.getByText('pg_terminate_backend · pid:47988 (orders blocker)')).toBeVisible();
    await expect(page.getByText('pending_approval')).toBeVisible();

    // Unapproved execution must fail with HTTP 409 HITL conflict banner
    await page.getByRole('button', { name: 'Execute' }).click();
    await expect(
      page.getByText(/HITL DBA approval required before executing mutating maintenance command/i),
    ).toBeVisible();

    // Explicit DBA approval unlocks execution
    await page.getByLabel('Approver name').fill('Staff DBA');
    await page.getByRole('button', { name: 'Approve' }).click();
    await expect(
      page.getByText('HITL approval recorded; action is now unlocked for execution.'),
    ).toBeVisible();
    await expect(page.getByText('approved', { exact: true })).toBeVisible();

    // Execution now succeeds
    await page.getByRole('button', { name: 'Execute' }).click();
    await expect(
      page.getByText('Maintenance command executed and logged to hash-chained audit trail.'),
    ).toBeVisible();
    await expect(page.getByText('executed', { exact: true })).toBeVisible();
  });

  test('verifies SHA-256 hash-chained audit ledger integrity', async ({ page }) => {
    await mockDbaApi(page, createInitialState());
    await page.goto('/');

    await page.getByRole('button', { name: /Audit Trail/i }).click();
    await expect(page.getByText('#1 cluster_snapshot_seeded (ai-dba-bootstrap)')).toBeVisible();
    await expect(
      page.getByText('#2 worker_slow_query_explain_sweep (celery-beat:slow_query_explain_sweep)'),
    ).toBeVisible();

    await page.getByRole('button', { name: /Verify Hash Chain/i }).click();
    await expect(page.getByText('Chain valid: true · Entries: 2')).toBeVisible();
  });
});
