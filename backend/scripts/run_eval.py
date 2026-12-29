from __future__ import annotations

import argparse
import json
from uuid import UUID

from sqlalchemy import select

from app.db.models import User, UserRole
from app.db.session import SessionLocal
from app.services.evaluation import (
    diff_runs,
    get_evaluation_with_cases,
    list_evaluations,
    run_evaluation,
)


def main() -> None:
    parser = argparse.ArgumentParser(description="ATLAS Phase 7 Evaluation Runner")
    parser.add_argument("--run", action="store_true", help="Execute an evaluation run")
    parser.add_argument("--name", default="cli-eval", help="Run name")
    parser.add_argument("--limit", type=int, default=None, help="Limit number of cases")
    parser.add_argument("--categories", default=None, help="Comma-separated categories")
    parser.add_argument("--list", action="store_true", help="List recent runs")
    parser.add_argument("--diff", nargs=2, metavar=("BASE_ID", "TARGET_ID"), help="Diff two run UUIDs")
    args = parser.parse_args()

    db = SessionLocal()
    try:
        if args.list:
            for r in list_evaluations(db, limit=20):
                rate = (r.passed_cases / r.total_cases * 100) if r.total_cases else 0.0
                print(
                    f"{r.id} | {r.run_name} | {r.status.value} | "
                    f"{r.passed_cases}/{r.total_cases} ({rate:.1f}%) | "
                    f"route={r.routing_accuracy} | faith={r.answer_faithfulness} | "
                    f"p95={r.p95_latency_ms}ms | cost=${r.total_cost_usd}"
                )
            return

        if args.diff:
            base = get_evaluation_with_cases(db, UUID(args.diff[0]))
            target = get_evaluation_with_cases(db, UUID(args.diff[1]))
            if not base or not target:
                raise SystemExit("One or both evaluation IDs not found.")
            print(json.dumps(diff_runs(base, target), indent=2, default=str))
            return

        if args.run:
            admin = db.scalars(select(User).where(User.role == UserRole.ADMIN).limit(1)).first()
            if admin is None:
                raise SystemExit("No admin user found in database.")
            cats = [c.strip() for c in args.categories.split(",")] if args.categories else None
            ev = run_evaluation(db, user_id=admin.id, run_name=args.name, limit=args.limit, categories=cats)
            print(
                json.dumps(
                    {
                        "id": str(ev.id),
                        "run_name": ev.run_name,
                        "total_cases": ev.total_cases,
                        "passed_cases": ev.passed_cases,
                        "routing_accuracy": ev.routing_accuracy,
                        "citation_accuracy": ev.citation_accuracy,
                        "answer_faithfulness": ev.answer_faithfulness,
                        "p50_latency_ms": (ev.config_snapshot or {}).get("p50_latency_ms"),
                        "p95_latency_ms": ev.p95_latency_ms,
                        "total_cost_usd": str(ev.total_cost_usd),
                    },
                    indent=2,
                )
            )
            return

        parser.print_help()
    finally:
        db.close()


if __name__ == "__main__":
    main()
