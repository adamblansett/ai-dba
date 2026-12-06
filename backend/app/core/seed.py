from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.audit import record_audit_event
from app.core.config import Settings
from app.diagnostics.models import ConnectionPoolMetric, LockSession
from app.migrations.models import MigrationCheck
from app.query_tuning.models import SlowQueryRecord
from app.reliability.models import BackupDrill, MaintenanceAction


async def seed_demo_data(
    session_factory: async_sessionmaker[AsyncSession], _settings: Settings
) -> None:
    """Idempotently populate realistic DBA telemetry, slow queries, DDL checks, and drills."""
    async with session_factory() as db:
        count = (
            await db.execute(select(func.count()).select_from(SlowQueryRecord))
        ).scalar_one()
        if count > 0:
            return

        q1 = SlowQueryRecord(
            fingerprint="q_orders_tenant_status",
            table_name="orders",
            sql_text=(
                "SELECT id, total_cents FROM orders "
                "WHERE tenant_id = $1 AND status = 'pending' ORDER BY created_at DESC;"
            ),
            explain_plan="Seq Scan on orders (cost=0.00..18420.50 rows=92400 width=48)",
            mean_exec_ms=842.4,
            calls=14200,
            scan_type="Seq Scan",
            recommended_index_sql=(
                "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_orders_tenant_status "
                "ON orders (tenant_id, status);"
            ),
            estimated_speedup_pct=86.0,
            safety_rating="non_destructive",
            rationale="[mock] Sequential scan filters 92k rows without composite index.",
            status="recommended",
        )
        q2 = SlowQueryRecord(
            fingerprint="q_audit_events_actor",
            table_name="audit_events",
            sql_text="SELECT * FROM audit_events WHERE actor_email = $1 LIMIT 50;",
            explain_plan="Seq Scan on audit_events (cost=0.00..9410.10 rows=44100 width=128)",
            mean_exec_ms=315.8,
            calls=3890,
            scan_type="Seq Scan",
            recommended_index_sql=(
                "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_audit_events_actor_email "
                "ON audit_events (actor_email);"
            ),
            estimated_speedup_pct=78.0,
            safety_rating="non_destructive",
            rationale="[mock] Filter column actor_email benefits from B-tree index.",
            status="recommended",
        )
        db.add_all([q1, q2])

        m1 = MigrationCheck(
            migration_name="20261206_add_invoices_idx.sql",
            ddl_sql="CREATE INDEX idx_invoices_customer_id ON invoices (customer_id);",
            risk_level="high",
            lock_impact="SHARE (blocks INSERT/UPDATE/DELETE)",
            findings="CREATE INDEX without CONCURRENTLY blocks writes for duration of build.",
            safe_rewrite=(
                "CREATE INDEX CONCURRENTLY idx_invoices_customer_id ON invoices (customer_id);"
            ),
            status="flagged",
        )
        db.add(m1)

        l1 = LockSession(
            pid=48102,
            blocked_by_pid=47988,
            state="waiting_lock",
            lock_mode="RowExclusiveLock",
            wait_seconds=34.6,
            target_relation="orders",
            query_snippet="UPDATE orders SET status = 'shipped' WHERE id = 99124;",
            recommendation="Inspect idle-in-transaction holder PID 47988 before terminating.",
            status="active",
        )
        l2 = LockSession(
            pid=47988,
            blocked_by_pid=None,
            state="idle in transaction",
            lock_mode="AccessShareLock",
            wait_seconds=128.2,
            target_relation="orders",
            query_snippet="BEGIN; SELECT * FROM orders WHERE tenant_id = 'acme' FOR UPDATE;",
            recommendation="Rollback stale transaction or terminate PID 47988 via HITL gate.",
            status="blocking",
        )
        db.add_all([l1, l2])

        p1 = ConnectionPoolMetric(
            pool_name="pgbouncer_primary_rw",
            active_conns=176,
            idle_in_tx=14,
            max_conns=200,
            utilization_pct=88.0,
            saturation_status="warning",
        )
        p2 = ConnectionPoolMetric(
            pool_name="pgbouncer_analytics_ro",
            active_conns=64,
            idle_in_tx=1,
            max_conns=150,
            utilization_pct=42.7,
            saturation_status="healthy",
        )
        db.add_all([p1, p2])

        d1 = BackupDrill(
            cluster_name="prod-pg16-us-east-1",
            wal_lag_seconds=0.8,
            rpo_target_seconds=30,
            restore_drill_status="passed",
            bloat_pct=31.4,
            projected_days_to_80pct=42,
            notes="Latest automated basebackup + WAL PITR drill completed in 4m12s.",
        )
        db.add(d1)

        a1 = MaintenanceAction(
            action_type="pg_terminate_backend",
            target_object="pid:47988 (orders blocker)",
            sql_command="SELECT pg_terminate_backend(47988);",
            risk_summary="Terminates active holding session; rolls back uncommitted transaction.",
            status="pending_approval",
        )
        a2 = MaintenanceAction(
            action_type="reindex_concurrently",
            target_object="public.orders_pkey",
            sql_command="REINDEX INDEX CONCURRENTLY public.orders_pkey;",
            risk_summary="Reclaims 31.4% index bloat with minimal SHARE UPDATE EXCLUSIVE lock.",
            status="pending_approval",
        )
        db.add_all([a1, a2])
        await db.flush()

        await record_audit_event(
            db,
            actor="ai-dba-bootstrap",
            action="cluster_snapshot_seeded",
            entity_type="backup_drill",
            entity_id=d1.id,
            summary="Initialized baseline query, lock, pool, and WAL reliability telemetry.",
        )
        await db.commit()
