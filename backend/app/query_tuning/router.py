import hashlib
import re
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit_event
from app.core.database import get_db
from app.core.llm import LLMRequest, LLMRouter
from app.query_tuning.connector import (
    PgStatEntry,
    import_pg_stat_statements,
    probe_read_only_pg_stat_statements,
)
from app.query_tuning.models import SlowQueryRecord

router = APIRouter(prefix="/query-tuning", tags=["query-tuning"])


class PgStatImportIn(BaseModel):
    entries: list[PgStatEntry] = Field(..., min_length=1, max_length=100)


class PgStatImportOut(BaseModel):
    imported: int
    skipped_duplicates: int
    records: list["SlowQueryOut"]


class PgStatProbeIn(BaseModel):
    dsn: str = Field(default="postgresql://readonly@localhost:5432/app", min_length=5)
    min_mean_ms: float = Field(default=100.0, gt=0)
    limit: int = Field(default=10, ge=1, le=50)
    dry_run: bool = True
    query_sql: str | None = None


class PgStatProbeOut(BaseModel):
    mode: str
    imported: int
    skipped_duplicates: int
    records: list["SlowQueryOut"]


class QueryAnalyzeIn(BaseModel):
    table_name: str = Field(..., min_length=1, max_length=80)
    sql_text: str = Field(..., min_length=8)
    explain_plan: str = Field(default="Seq Scan on table (cost=0.00..4520.00 rows=84000)")
    mean_exec_ms: float = Field(default=320.0, gt=0)
    calls: int = Field(default=100, ge=1)


class SlowQueryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    fingerprint: str
    table_name: str
    sql_text: str
    explain_plan: str
    mean_exec_ms: float
    calls: int
    scan_type: str
    recommended_index_sql: str
    estimated_speedup_pct: float
    safety_rating: str
    rationale: str
    status: str
    created_at: datetime


def _infer_index_recommendation(
    table_name: str, sql_text: str, explain_plan: str
) -> tuple[str, str, float]:
    lowered_plan = explain_plan.lower()
    scan_type = "Seq Scan" if "seq scan" in lowered_plan else "Index Filter"
    where_cols = re.findall(r"\bwhere\s+([a-zA-Z_][a-zA-Z0-9_]*)\b", sql_text, flags=re.IGNORECASE)
    and_cols = re.findall(r"\band\s+([a-zA-Z_][a-zA-Z0-9_]*)\b", sql_text, flags=re.IGNORECASE)
    cols: list[str] = []
    for col in [*where_cols, *and_cols]:
        if col.lower() not in cols:
            cols.append(col.lower())
    if not cols:
        cols = ["created_at"]
    safe_table = re.sub(r"[^a-zA-Z0-9_]", "_", table_name.strip().lower())
    idx_name = f"idx_{safe_table}_{'_'.join(cols[:3])}"[:60]
    col_list = ", ".join(cols[:3])
    rec_sql = f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {idx_name} ON {safe_table} ({col_list});"
    speedup = 78.0 if scan_type == "Seq Scan" else 42.0
    return scan_type, rec_sql, speedup


@router.get("", response_model=list[SlowQueryOut])
async def list_slow_queries(db: AsyncSession = Depends(get_db)) -> list[SlowQueryOut]:
    """List profiled slow queries ordered by mean execution latency descending."""
    rows = (
        (await db.execute(select(SlowQueryRecord).order_by(SlowQueryRecord.mean_exec_ms.desc())))
        .scalars()
        .all()
    )
    return [SlowQueryOut.model_validate(r) for r in rows]


@router.post("/analyze", response_model=SlowQueryOut, status_code=status.HTTP_201_CREATED)
async def analyze_slow_query(
    payload: QueryAnalyzeIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> SlowQueryOut:
    """Analyze a slow query and EXPLAIN plan to synthesize a CONCURRENT index fix."""
    scan_type, rec_sql, speedup = _infer_index_recommendation(
        payload.table_name, payload.sql_text, payload.explain_plan
    )
    llm_router: LLMRouter = request.app.state.llm_router
    llm_res = await llm_router.generate(
        LLMRequest(
            task="query_tuning",
            system_prompt=(
                "You are a PostgreSQL performance DBA. Suggest safe non-blocking indexes."
            ),
            user_prompt=f"SQL: {payload.sql_text}\nEXPLAIN: {payload.explain_plan}",
            context={"sql": payload.sql_text},
        )
    )
    fp = hashlib.sha256(payload.sql_text.strip().encode("utf-8")).hexdigest()[:16]
    record = SlowQueryRecord(
        fingerprint=fp,
        table_name=payload.table_name.strip(),
        sql_text=payload.sql_text.strip(),
        explain_plan=payload.explain_plan.strip(),
        mean_exec_ms=round(payload.mean_exec_ms, 2),
        calls=payload.calls,
        scan_type=scan_type,
        recommended_index_sql=rec_sql,
        estimated_speedup_pct=speedup,
        safety_rating="non_destructive",
        rationale=f"[{llm_res.provider}] {llm_res.content}",
        status="recommended",
    )
    db.add(record)
    await db.flush()
    await record_audit_event(
        db,
        actor="ai-dba-tuner",
        action="query_analyzed",
        entity_type="slow_query",
        entity_id=record.id,
        summary=f"Analyzed {record.table_name} ({record.mean_exec_ms}ms) -> {rec_sql}",
        metadata={"speedup_pct": speedup, "scan_type": scan_type},
    )
    await db.commit()
    await db.refresh(record)
    return SlowQueryOut.model_validate(record)


@router.post("/{query_id}/accept", response_model=SlowQueryOut)
async def accept_recommendation(
    query_id: str, db: AsyncSession = Depends(get_db)
) -> SlowQueryOut:
    """Mark a slow-query index recommendation as queued for deployment."""
    row = (
        await db.execute(select(SlowQueryRecord).where(SlowQueryRecord.id == query_id))
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Slow query record not found")
    row.status = "accepted"
    await record_audit_event(
        db,
        actor="dba-reviewer",
        action="index_recommendation_accepted",
        entity_type="slow_query",
        entity_id=row.id,
        summary=f"Accepted CONCURRENT index plan for {row.table_name}",
    )
    await db.commit()
    await db.refresh(row)
    return SlowQueryOut.model_validate(row)


@router.post(
    "/pg-stat-statements/import",
    response_model=PgStatImportOut,
    status_code=status.HTTP_201_CREATED,
)
async def import_pg_stat_batch(
    payload: PgStatImportIn, db: AsyncSession = Depends(get_db)
) -> PgStatImportOut:
    """Import pg_stat_statements rows, deduplicate fingerprints, and suggest CONCURRENT indexes."""
    imported, skipped = await import_pg_stat_statements(
        db, payload.entries, _infer_index_recommendation
    )
    return PgStatImportOut(
        imported=len(imported),
        skipped_duplicates=skipped,
        records=[SlowQueryOut.model_validate(r) for r in imported],
    )


@router.post("/pg-stat-statements/probe", response_model=PgStatProbeOut)
async def run_pg_stat_probe(
    payload: PgStatProbeIn, db: AsyncSession = Depends(get_db)
) -> PgStatProbeOut:
    """Execute a read-only guarded pg_stat_statements probe (supports dry-run mode)."""
    try:
        mode, entries = probe_read_only_pg_stat_statements(
            dsn=payload.dsn,
            min_mean_ms=payload.min_mean_ms,
            limit=payload.limit,
            dry_run=payload.dry_run,
            query_sql=payload.query_sql,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    imported, skipped = await import_pg_stat_statements(
        db,
        entries,
        _infer_index_recommendation,
        actor="ai-dba-pgstat-probe",
    )
    return PgStatProbeOut(
        mode=mode,
        imported=len(imported),
        skipped_duplicates=skipped,
        records=[SlowQueryOut.model_validate(r) for r in imported],
    )
