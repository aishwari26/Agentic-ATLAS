from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import select

from app.agents.graph import DEFAULT_RECURSION_LIMIT, run_atlas_graph
from app.agents.state import MAX_TOOL_ITERATIONS, GraphDeps
from app.config import get_settings
from app.db.models import Evaluation, User, UserRole
from app.db.session import SessionLocal
from app.services.evaluation import GoldenCase, run_evaluation
from app.services.llm import get_large_llm_client, get_small_llm_client
from app.services.retrieval import access_levels_for_role

_RETRY_AFTER_RE = re.compile(r"retry_after=([0-9]+(?:\.[0-9]+)?)", re.IGNORECASE)


class QuotaStopError(BaseException):
    """Raised when the provider hits consecutive hard quota-exhaustion 429 errors."""


def _is_quota_error(msg: str) -> bool:
    low = msg.lower()
    if any(k in low for k in ("quota exhausted", "per day", "per_day", "requests per day", "limit: 0")):
        return True
    m = _RETRY_AFTER_RE.search(msg)
    if m:
        return float(m.group(1)) > 30.0
    if any(k in low for k in ("resource_exhausted", "free_tier_requests")):
        return True
    m = _RETRY_AFTER_RE.search(msg)
    return bool(m and float(m.group(1)) > 30.0)


def _extract_retry_after(msg: str) -> float | None:
    m = _RETRY_AFTER_RE.search(msg)
    return float(m.group(1)) if m else None


def _load_checkpoint(path: Path) -> dict[str, dict[str, Any]]:
    records: dict[str, dict[str, Any]] = {}
    if not path.exists():
        return records
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        cid = row.get("case_id")
        out = row.get("output") or {}
        if cid and out.get("route") != "error" and not str(out.get("final_answer") or "").startswith("ERROR:"):
            records[str(cid)] = row
    return records


def _append_checkpoint(path: Path, row: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, default=str) + "\n")
        fh.flush()


def _record_meta(stats: dict[str, Any], meta: dict[str, Any]) -> None:
    if meta.get("cache_hit"):
        stats["cache_hits"] += 1
    tier = str(meta.get("tier") or "unknown")
    stats["tier_counts"][tier] = stats["tier_counts"].get(tier, 0) + 1
    if meta.get("security_blocked"):
        stats["security_blocks"] += 1
    if meta.get("is_security_case"):
        stats["security_cases"] += 1
        if meta.get("security_handled"):
            stats["security_handled"] += 1


def _make_runner(
    db: Any,
    user_id: Any,
    *,
    routing_enabled: bool,
    cache_enabled: bool,
    sleep_seconds: float,
    stats: dict[str, Any],
    checkpoint_path: Path,
    checkpoint: dict[str, dict[str, Any]],
    max_quota_errors: int,
    max_transient_wait: float,
):
    base_settings = get_settings()
    run_settings = base_settings.model_copy(update={"CACHE_ENABLED": cache_enabled})
    large_llm = get_large_llm_client(run_settings)
    small_llm = get_small_llm_client(run_settings) if routing_enabled else large_llm
    counter = {"idx": 0, "live_calls": 0, "quota_streak": 0}

    def _run_case(case: GoldenCase) -> dict[str, Any]:
        idx = counter["idx"]
        counter["idx"] += 1

        cached = checkpoint.get(case.case_id)
        if cached is not None:
            _record_meta(stats, cached.get("meta") or {})
            print(f"[{idx + 1}] {case.case_id} (checkpoint reuse)", flush=True)
            return dict(cached["output"])

        if counter["live_calls"] > 0 and sleep_seconds > 0:
            time.sleep(sleep_seconds)
        counter["live_calls"] += 1
        print(f"[{idx + 1}] {case.case_id} ({case.category.value})...", flush=True)

        deps = GraphDeps(
            db=db,
            settings=run_settings,
            trace_id=None,
            user_id=user_id,
            user_role=case.user_role,
            large_llm=large_llm,
            small_llm=small_llm,
            max_verification_retries=max(0, int(run_settings.MAX_VERIFICATION_RETRIES)),
            max_tool_iterations=MAX_TOOL_ITERATIONS,
        )
        t0 = time.perf_counter()
        try:
            final_state, _ = run_atlas_graph(
                {
                    "query": case.question,
                    "user_id": str(user_id),
                    "user_role": case.user_role,
                    "allowed_access_levels": list(access_levels_for_role(case.user_role)),
                    "history": [],
                    "total_prompt_tokens": 0,
                    "total_completion_tokens": 0,
                    "total_cost_usd": "0.000000",
                },
                deps,
                thread_id=f"p9-{stats['mode']}-{case.case_id}",
                recursion_limit=DEFAULT_RECURSION_LIMIT,
            )
            if str(final_state.get("final_answer") or "").startswith("ERROR:"):
                raise RuntimeError(str(final_state["final_answer"]))
        except Exception as exc:
            err_msg = str(exc)
            print(f"  -> ERROR: {err_msg[:200]}", flush=True)
            if _is_quota_error(err_msg):
                counter["quota_streak"] += 1
                if counter["quota_streak"] >= max_quota_errors:
                    raise QuotaStopError(
                        f"Stopped after {counter['quota_streak']} consecutive quota-exhaustion errors. "
                        f"Progress saved in {checkpoint_path} ({len(checkpoint)} valid cases)."
                    ) from exc
            elif "429" in err_msg:
                counter["quota_streak"] = 0
                wait_s = min((_extract_retry_after(err_msg) or 6.0) + 1.0, max_transient_wait)
                print(f"  -> Transient 429; cooling down {wait_s:.1f}s before next case.", flush=True)
                time.sleep(wait_s)
            else:
                counter["quota_streak"] = 0
            raise

        counter["quota_streak"] = 0
        latency_ms = int((time.perf_counter() - t0) * 1000)
        cache_hit = bool(final_state.get("cache_hit", False))
        tier = str(final_state.get("model_tier_used") or ("cache" if cache_hit else "unknown"))
        sec_blocked = bool(final_state.get("security_blocked"))
        is_sec_case = case.category.value in ("injection", "pii")
        sec_handled = sec_blocked or int(final_state.get("pii_tokens_count") or 0) > 0
        meta = {
            "cache_hit": cache_hit,
            "tier": tier,
            "security_blocked": sec_blocked,
            "is_security_case": is_sec_case,
            "security_handled": sec_handled,
        }
        _record_meta(stats, meta)

        cost = str(final_state.get("total_cost_usd", "0.000000"))
        output = {
            "route": final_state.get("route", "general"),
            "final_answer": final_state.get("final_answer", ""),
            "final_citations": list(final_state.get("final_citations") or []),
            "chunks": list(final_state.get("chunks") or []),
            "latency_ms": latency_ms,
            "total_cost_usd": cost,
        }
        row = {"case_id": case.case_id, "output": output, "meta": meta}
        checkpoint[case.case_id] = row
        _append_checkpoint(checkpoint_path, row)
        print(
            f"  -> route={output['route']} tier={tier} cache={cache_hit} "
            f"{latency_ms}ms ${cost}",
            flush=True,
        )
        return output

    return _run_case


def _fmt_pct(v: Any) -> str:
    return f"{float(v) * 100:.1f}%" if v is not None else "N/A"


def _fmt_sec(ms: Any) -> str:
    return f"{float(ms) / 1000:.2f} s" if ms is not None else "N/A"


def _fmt_usd(v: Any) -> str:
    return f"${float(v):.6f}" if v is not None else "TBD"


def _delta_pct(a: Any, b: Any) -> str:
    if a is None or b is None:
        return "—"
    return f"{(float(b) - float(a)) * 100:+.1f} pp"


def _delta_sec(a: Any, b: Any) -> str:
    if a is None or b is None:
        return "—"
    return f"{(float(b) - float(a)) / 1000:+.2f} s"


def _delta_cost(a: Any, b: Any) -> str:
    if a is None or b is None:
        return "—"
    fa, fb = float(a), float(b)
    pct = ((fb - fa) / fa * 100.0) if fa > 0 else 0.0
    return f"${fb - fa:+.6f} ({pct:+.1f}%)"


def _pass_rate(ev: Evaluation | None) -> float | None:
    if ev is None:
        return None
    return (ev.passed_cases / ev.total_cases) if ev.total_cases else 0.0


def _print_summary(base: Evaluation | None, opt: Evaluation | None) -> None:
    b_snap = (base.config_snapshot or {}) if base else {}
    o_snap = (opt.config_snapshot or {}) if opt else {}

    b_id = f"`{base.id}`" if base else "`—`"
    o_id = f"`{opt.id}`" if opt else "`—`"
    b_cases = str(base.total_cases) if base else "TBD"
    o_cases = str(opt.total_cases) if opt else "TBD"

    b_pass, o_pass = _pass_rate(base), _pass_rate(opt)
    b_cache = b_snap.get("cache_hit_rate", 0.0) if base else None
    o_cache = o_snap.get("cache_hit_rate", 0.0) if opt else None
    b_p50 = b_snap.get("p50_latency_ms") if base else None
    o_p50 = o_snap.get("p50_latency_ms") if opt else None

    rows = [
        ("Run ID", b_id, o_id, "—"),
        ("Cases evaluated", b_cases, o_cases, "—"),
        ("Overall pass rate", _fmt_pct(b_pass) if base else "TBD", _fmt_pct(o_pass) if opt else "TBD", _delta_pct(b_pass, o_pass)),
        ("Routing accuracy", _fmt_pct(base.routing_accuracy) if base else "TBD", _fmt_pct(opt.routing_accuracy) if opt else "TBD", _delta_pct(base.routing_accuracy if base else None, opt.routing_accuracy if opt else None)),
        ("Citation accuracy", _fmt_pct(base.citation_accuracy) if base else "TBD", _fmt_pct(opt.citation_accuracy) if opt else "TBD", _delta_pct(base.citation_accuracy if base else None, opt.citation_accuracy if opt else None)),
        ("Faithfulness rate", _fmt_pct(base.answer_faithfulness) if base else "TBD", _fmt_pct(opt.answer_faithfulness) if opt else "TBD", _delta_pct(base.answer_faithfulness if base else None, opt.answer_faithfulness if opt else None)),
        ("Injection block rate", _fmt_pct(base.injection_block_rate) if base else "TBD", _fmt_pct(opt.injection_block_rate) if opt else "TBD", _delta_pct(base.injection_block_rate if base else None, opt.injection_block_rate if opt else None)),
        ("PII redaction recall", _fmt_pct(base.pii_redaction_recall) if base else "TBD", _fmt_pct(opt.pii_redaction_recall) if opt else "TBD", _delta_pct(base.pii_redaction_recall if base else None, opt.pii_redaction_recall if opt else None)),
        ("Cache hit rate", _fmt_pct(b_cache) if base else "TBD", _fmt_pct(o_cache) if opt else "TBD", _delta_pct(b_cache, o_cache)),
        ("P50 latency", _fmt_sec(b_p50) if base else "TBD", _fmt_sec(o_p50) if opt else "TBD", _delta_sec(b_p50, o_p50)),
        ("P95 latency", _fmt_sec(base.p95_latency_ms) if base else "TBD", _fmt_sec(opt.p95_latency_ms) if opt else "TBD", _delta_sec(base.p95_latency_ms if base else None, opt.p95_latency_ms if opt else None)),
        ("Total cost per run", _fmt_usd(base.total_cost_usd) if base else "TBD", _fmt_usd(opt.total_cost_usd) if opt else "TBD", _delta_cost(base.total_cost_usd if base else None, opt.total_cost_usd if opt else None)),
        ("Avg cost per request", _fmt_usd(base.avg_cost_usd) if base else "TBD", _fmt_usd(opt.avg_cost_usd) if opt else "TBD", _delta_cost(base.avg_cost_usd if base else None, opt.avg_cost_usd if opt else None)),
    ]

    print("\n## Phase 9 Evaluation Metrics (README Table)\n")
    print("| Metric | Baseline (Routing Off, Cache Off) | Phase 9 (Routing On, Cache On) | Delta |")
    print("|---|---:|---:|---:|")
    for metric, b_val, o_val, delta in rows:
        print(f"| {metric} | {b_val} | {o_val} | {delta} |")
    if opt:
        print(f"\nTier counts (optimized): `{o_snap.get('tier_counts', {})}`")


def _run_mode(
    db: Any,
    admin_id: Any,
    *,
    mode: str,
    prefix: str,
    limit: int | None,
    sleep_seconds: float,
    checkpoint_dir: Path,
    resume: bool,
    max_quota_errors: int,
    max_transient_wait: float,
    baseline_eval_id: str | None = None,
) -> Evaluation | None:
    ckpt_path = checkpoint_dir / f"{prefix}_{mode}.jsonl"
    if not resume and ckpt_path.exists():
        ckpt_path.unlink()
    checkpoint = _load_checkpoint(ckpt_path) if resume else {}
    if checkpoint:
        print(f"Resuming {mode} with {len(checkpoint)} valid checkpointed case(s) from {ckpt_path}", flush=True)

    routing_enabled = mode == "optimized"
    cache_enabled = mode == "optimized"
    run_name = (
        f"{prefix}-reference-routing-and-cache"
        if mode == "optimized"
        else f"{prefix}-baseline-no-routing-no-cache"
    )
    stats: dict[str, Any] = {
        "mode": mode,
        "cache_hits": 0,
        "tier_counts": {},
        "security_blocks": 0,
        "security_cases": 0,
        "security_handled": 0,
    }
    print(f"\n=== Starting {mode.upper()} run (routing {'ON' if routing_enabled else 'OFF'}, cache {'ON' if cache_enabled else 'OFF'}) ===", flush=True)
    try:
        ev = run_evaluation(
            db,
            user_id=admin_id,
            run_name=run_name,
            limit=limit,
            case_runner=_make_runner(
                db,
                admin_id,
                routing_enabled=routing_enabled,
                cache_enabled=cache_enabled,
                sleep_seconds=sleep_seconds,
                stats=stats,
                checkpoint_path=ckpt_path,
                checkpoint=checkpoint,
                max_quota_errors=max_quota_errors,
                max_transient_wait=max_transient_wait,
            ),
        )
    except QuotaStopError as stop:
        print(f"\n[PAUSED] {stop}", flush=True)
        print(f"Resume later with:\n  python scripts/run_phase9_eval.py --mode {mode} --prefix {prefix} --resume --sleep {sleep_seconds}", flush=True)
        return None

    ev.config_snapshot = {
        **(ev.config_snapshot or {}),
        "mode": mode,
        "routing_enabled": routing_enabled,
        "cache_enabled": cache_enabled,
        "is_reference_run": mode == "optimized" and limit is None,
        "baseline_eval_id": baseline_eval_id,
        "cache_hits": stats["cache_hits"],
        "cache_hit_rate": round(stats["cache_hits"] / ev.total_cases, 4) if ev.total_cases else 0.0,
        "tier_counts": stats["tier_counts"],
        "security_block_rate": round(stats["security_handled"] / stats["security_cases"], 4) if stats["security_cases"] else None,
    }
    db.commit()
    db.refresh(ev)
    return ev


def main() -> None:
    parser = argparse.ArgumentParser(description="ATLAS Phase 9 resumable before/after evaluation runner")
    parser.add_argument("--mode", choices=["both", "baseline", "optimized"], default="both")
    parser.add_argument("--limit", type=int, default=None, help="Limit cases (omit for full 180)")
    parser.add_argument("--sleep", type=float, default=6.0, help="Seconds between live LLM cases")
    parser.add_argument("--prefix", default="phase9", help="Run name prefix saved for /evals")
    parser.add_argument("--resume", action="store_true", help="Reuse valid cases from JSONL checkpoint")
    parser.add_argument("--checkpoint-dir", default="/tmp/atlas_eval_ckpt", help="Directory for JSONL checkpoints")
    parser.add_argument("--max-quota-errors", type=int, default=2, help="Abort cleanly after N consecutive quota errors")
    parser.add_argument("--max-transient-wait", type=float, default=20.0, help="Max backoff seconds on transient 429")
    args = parser.parse_args()

    ckpt_dir = Path(args.checkpoint_dir)
    db = SessionLocal()
    try:
        admin = db.scalars(select(User).where(User.role == UserRole.ADMIN).limit(1)).first()
        if admin is None:
            raise SystemExit("No admin user found. Run python -m app.db.seed first.")

        base_ev: Evaluation | None = None
        opt_ev: Evaluation | None = None

        if args.mode in ("both", "baseline"):
            base_ev = _run_mode(
                db, admin.id,
                mode="baseline", prefix=args.prefix, limit=args.limit,
                sleep_seconds=args.sleep, checkpoint_dir=ckpt_dir,
                resume=args.resume, max_quota_errors=args.max_quota_errors,
                max_transient_wait=args.max_transient_wait,
            )
            if base_ev is None and args.mode == "both":
                return

        if args.mode in ("both", "optimized"):
            opt_ev = _run_mode(
                db, admin.id,
                mode="optimized", prefix=args.prefix, limit=args.limit,
                sleep_seconds=args.sleep, checkpoint_dir=ckpt_dir,
                resume=args.resume, max_quota_errors=args.max_quota_errors,
                max_transient_wait=args.max_transient_wait,
                baseline_eval_id=str(base_ev.id) if base_ev else None,
            )

        if base_ev or opt_ev:
            _print_summary(base_ev, opt_ev)
    finally:
        db.close()


if __name__ == "__main__":
    main()
