import hashlib
import re
from collections.abc import Callable

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit_event
from app.query_tuning.models import SlowQueryRecord

_READ_ONLY_START_RE = re.compile(r"^\s*(SELECT|EXPLAIN|WITH)\b", flags=re.IGNORECASE)
_FORBIDDEN_SQL_RE = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|TRUNCATE|CREATE|GRANT|REVOKE|COPY|VACUUM|CALL|DO)\b",
    flags=re.IGNORECASE,
)

DEFAULT_PG_STAT_SQL = (
    "SELECT query, mean_exec_time, calls FROM pg_stat_statements "
    "WHERE mean_exec_time >= :min_mean_ms ORDER BY mean_exec_time DESC LIMIT :limit"
)


class PgStatEntry(BaseModel):
    """Normalized pg_stat_statements row candidate for non-blocking index tuning."""

    query: str = Field(..., min_length=8)
    table_name: str = Field(..., min_length=1, max_length=80)
    mean_exec_ms: float = Field(..., gt=0)
    calls: int = Field(default=1, ge=1)
    explain_plan: str | None = None


def validate_read_only_sql(sql: str) -> None:
    """Reject mutating or multi-statement SQL to keep live probes strictly read-only."""
    stripped = sql.strip()
    if not stripped:
        raise ValueError("SQL query must not be empty.")
    without_trailing_semi = stripped.rstrip(";").strip()
    if ";" in without_trailing_semi:
        raise ValueError("Multi-statement SQL is prohibited in read-only probe mode.")
    if not _READ_ONLY_START_RE.match(without_trailing_semi):
        raise ValueError("Only SELECT, WITH, or EXPLAIN statements are permitted in probe mode.")
    match = _FORBIDDEN_SQL_RE.search(without_trailing_semi)
    if match:
        raise ValueError(
            f"Forbidden mutating SQL keyword '{match.group(1).upper()}' in read-only probe."
        )


def _infer_plan_text(table_name: str, explain_plan: str | None) -> str:
    if explain_plan and explain_plan.strip():
        return explain_plan.strip()
    return f"Seq Scan on {table_name.strip().lower()} (cost=0.00..6400.00 rows=52000)"


async def import_pg_stat_statements(
    db: AsyncSession,
    entries: list[PgStatEntry],
    infer_index: Callable[[str, str, str], tuple[str, str, float]],
    *,
    actor: str = "ai-dba-pgstat-import",
) -> tuple[list[SlowQueryRecord], int]:
    """Deduplicate pg_stat_statements entries by SHA-256 fingerprint and store index plans."""
    existing_fps = set(
        (await db.execute(select(SlowQueryRecord.fingerprint))).scalars().all()
    )
    imported: list[SlowQueryRecord] = []
    skipped = 0

    for entry in entries:
        normalized_sql = entry.query.strip()
        fp = hashlib.sha256(normalized_sql.encode("utf-8")).hexdigest()[:16]
        if fp in existing_fps:
            skipped += 1
            continue
        existing_fps.add(fp)

        plan_text = _infer_plan_text(entry.table_name, entry.explain_plan)
        scan_type, rec_sql, speedup = infer_index(entry.table_name, normalized_sql, plan_text)
        record = SlowQueryRecord(
            fingerprint=fp,
            table_name=entry.table_name.strip(),
            sql_text=normalized_sql,
            explain_plan=plan_text,
            mean_exec_ms=round(entry.mean_exec_ms, 2),
            calls=entry.calls,
            scan_type=scan_type,
            recommended_index_sql=rec_sql,
            estimated_speedup_pct=speedup,
            safety_rating="non_destructive",
            rationale=f"[pg_stat_statements] {entry.calls} calls avg {entry.mean_exec_ms:.1f}ms",
            status="recommended",
        )
        db.add(record)
        imported.append(record)

    if imported:
        await db.flush()
        await record_audit_event(
            db,
            actor=actor,
            action="pg_stat_statements_imported",
            entity_type="slow_query_batch",
            entity_id=imported[0].id,
            summary=(
                f"Imported {len(imported)} slow queries from pg_stat_statements "
                f"(skipped {skipped} duplicates)"
            ),
            metadata={"imported": len(imported), "skipped_duplicates": skipped},
        )
        await db.commit()
        for record in imported:
            await db.refresh(record)

    return imported, skipped


def probe_read_only_pg_stat_statements(
    *,
    dsn: str,
    min_mean_ms: float = 100.0,
    limit: int = 20,
    dry_run: bool = True,
    query_sql: str | None = None,
) -> tuple[str, list[PgStatEntry]]:
    """Validate read-only SQL and return a dry-run snapshot for offline telemetry verification."""
    sql = query_sql or DEFAULT_PG_STAT_SQL
    validate_read_only_sql(sql)

    if dry_run:
        candidates = [
            PgStatEntry(
                query=(
                    "SELECT id, status, updated_at FROM invoices "
                    "WHERE organization_id = $1 AND status = 'open' ORDER BY updated_at DESC;"
                ),
                table_name="invoices",
                mean_exec_ms=max(min_mean_ms, 412.6),
                calls=1840,
            ),
            PgStatEntry(
                query=(
                    "SELECT id, payload_hash FROM audit_events "
                    "WHERE tenant_id = $1 AND created_at >= NOW() - INTERVAL '7 days';"
                ),
                table_name="audit_events",
                mean_exec_ms=max(min_mean_ms, 268.4),
                calls=620,
            ),
        ]
        filtered = [c for c in candidates if c.mean_exec_ms >= min_mean_ms][:limit]
        return "dry_run", filtered

    if not dsn.strip().lower().startswith(("postgresql://", "postgres://")):
        raise ValueError("Live probe requires a postgresql:// read-only connection string.")
    raise ValueError(
        "Live TCP pg_stat_statements probe requires an active read-replica driver; "
        "run with dry_run=true or push telemetry via /pg-stat-statements/import."
    )
