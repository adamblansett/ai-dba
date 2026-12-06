import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import App from '../App';

function createMockFetch() {
  return vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    const okJson = (data: unknown) => ({ ok: true, status: 200, json: async () => data });

    if (url.endsWith('/api/v1/health')) {
      return okJson({
        status: 'ok',
        service: 'ai-dba',
        app_name: 'AI Database Administrator',
        version: '1.0.0',
        environment: 'test',
        llm_provider: 'mock',
      });
    }
    if (url.endsWith('/api/v1/dashboard/summary')) {
      return okJson({
        slow_queries_count: 2,
        flagged_migrations: 1,
        active_lock_waits: 2,
        peak_pool_utilization_pct: 88.0,
        wal_lag_seconds: 0.8,
        table_bloat_pct: 31.4,
        pending_hitl_actions: 2,
        executed_actions: 0,
      });
    }
    if (url.endsWith('/api/v1/query-tuning')) {
      return okJson([
        {
          id: 'q-1',
          fingerprint: 'abc',
          table_name: 'orders',
          sql_text: 'SELECT * FROM orders',
          explain_plan: 'Seq Scan',
          mean_exec_ms: 842.4,
          calls: 120,
          scan_type: 'Seq Scan',
          recommended_index_sql: 'CREATE INDEX CONCURRENTLY idx_orders ON orders (tenant_id);',
          estimated_speedup_pct: 86,
          safety_rating: 'non_destructive',
          rationale: '[mock] Sequential scan',
          status: 'recommended',
          created_at: '2026-12-06T00:00:00Z',
        },
      ]);
    }
    if (url.endsWith('/api/v1/audit/verify')) {
      return okJson({ valid: true, total_entries: 1, latest_hash: 'h1', broken_at_sequence: null });
    }
    return okJson([]);
  });
}

describe('AI Database Administrator workbench', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('renders live API health, KPI metrics, and interactive tabs', async () => {
    vi.stubGlobal('fetch', createMockFetch());
    const user = userEvent.setup();

    render(<App />);

    expect(screen.getByRole('heading', { name: 'AI Database Administrator' })).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.getByText(/API Healthy \(mock\)/i)).toBeInTheDocument();
    });
    expect(screen.getByText('Slow Queries Profiled')).toBeInTheDocument();
    expect(screen.getByText('88%')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /Query Tuning/i }));
    await waitFor(() => {
      expect(screen.getByText(/CREATE INDEX CONCURRENTLY idx_orders/i)).toBeInTheDocument();
    });
  });
});
