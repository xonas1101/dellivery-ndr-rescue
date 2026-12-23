"""Eval CLI: replay the gold conversations against the in-process mock TMS and score them (C-06).

    PYTHONIOENCODING=utf-8 python eval/run.py --mode orchestrator --chaos --seed 1

    python eval/run.py --ci        # the CI gate (C-12): orchestrator mode, chaos, gold + extra cases

Exit 0 only when all of these hold, in every run (`replay.Report.gate_failures`): overall >= 90%;
no-write 100%; 0 wrong writes, writes before the customer confirmed, must-reject violations, double
bookings, false success claims and promise-guard hits; 100% on opt_out and
close_politely; >= 90% on every gold action and every language with at least 10 cases. `--ci` also
needs >= 90% on the gold set and on the extra set separately. Exit 1 when a rule fails; 2 on a usage
error. See eval/README.md.
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from eval import replay  # noqa: E402  (imports no app module)


def _csv(value: str | None) -> list[str] | None:
    return [v.strip() for v in value.split(",") if v.strip()] if value else None


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Replay and score the gold NDR conversations.")
    p.add_argument("--mode", choices=("orchestrator", "hooks"), default="orchestrator")
    p.add_argument("--orchestrator", default=None,
                   help=f"dotted path to a C1 module or object (default {replay.DEFAULT_ORCHESTRATOR}); "
                        "e.g. eval.doubles.oracle")
    p.add_argument("--chaos", action="store_true", help="mock chaos on: 30%% 500s, 50%% lost writes (off = both 0)")
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--limit", type=int, default=None, help="first N cases after filtering")
    p.add_argument("--actions", default=None, help="comma-separated gold actions, e.g. reattempt,opt_out")
    p.add_argument("--cases", default=None, help="comma-separated case ids, e.g. CONV001,CONV055; a .jsonl file path is read as --data")
    p.add_argument("--rate-limit", type=int, default=None,
                   help="real limits: our limiter at N/min with real sleeps, the mock at 30/min")
    p.add_argument("--ci", action="store_true", help="the CI gate: chaos on and, unless --data/--cases/--actions/--limit select cases, the gold "
                        "plus the extra set (each gated on its own accuracy); prints a one-line JSON summary last")
    p.add_argument("--data", default=None,
                   help=f"cases file (default the gold set); the I-01 adversarial set is {replay.ADVERSARIAL_FILE.relative_to(ROOT)}")
    p.add_argument("--out", default=str(replay.RESULTS_DIR), help="results directory (gitignored)")
    p.add_argument("--no-save", action="store_true")
    p.add_argument("--progress", action="store_true", help="print one line per case")
    p.add_argument("--verbose", action="store_true", help="show app/httpx warnings (retries under chaos)")
    p.add_argument("--all-failures", action="store_true", help="list every failure (default: the first 25)")
    p.add_argument("--llm-fake", choices=("unclear", "hostile"), default=None,
                   help="C-08: switch the LLM fallback on against a scripted in-process model (no network); "
                        "see eval/llm_fakes.py")
    p.add_argument("--min-llm-requests", type=int, default=None,
                   help="with --llm-fake: exit 1 unless the fake model got at least N requests (R-05 L4: the "
                        "long-tail set must really reach the LLM)")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.cases and args.cases.endswith(".jsonl") and Path(args.cases).is_file():
        # C-09 AC1 spells the extra set as `--cases eval/extra_cases.jsonl`: a cases FILE is `--data`.
        args.data, args.cases = args.cases, None
    ci_sets = args.ci and not (args.data or args.cases or args.actions or args.limit)
    args.chaos = args.chaos or args.ci
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    replay.prepare_env(hooks=args.mode == "hooks")  # before any app import (C2.5 item 1)
    if not args.verbose:
        # Under chaos the client logs every retried 5xx; keep the report readable.
        for name in ("app", "agent", "tms", "writeback", "poller", "httpx", "apscheduler"):
            logging.getLogger(name).setLevel(logging.ERROR)
    llm_stats = None
    if args.llm_fake:
        from eval import llm_fakes  # after prepare_env: it imports app modules

        llm_stats = llm_fakes.install(args.llm_fake)
    try:
        cases = replay.load_cases(args.data or replay.DATA_FILE, actions=_csv(args.actions), cases=_csv(args.cases),
                                  limit=args.limit)
        extra = replay.load_cases(replay.EXTRA_FILE) if ci_sets else []
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    if not cases:
        print("error: no cases selected", file=sys.stderr)
        return 2
    try:
        orch = replay.resolve_orchestrator(args.orchestrator) if args.mode == "orchestrator" else None
    except (ImportError, AttributeError, TypeError) as e:
        print(f"error: cannot load orchestrator {args.orchestrator or replay.DEFAULT_ORCHESTRATOR}: {type(e).__name__}: {e}",
              file=sys.stderr)
        return 2

    def progress(i: int, n: int, r: replay.CaseResult) -> None:
        print(f"[{i}/{n}] {r.case_id} {r.action}/{r.language} {'ok' if r.correct else 'FAIL ' + '; '.join(r.reasons)}",
              flush=True)

    try:
        report = replay.run(cases + extra, orchestrator=orch, mode=args.mode, chaos=args.chaos, seed=args.seed,
                            rate_limit=args.rate_limit, progress=progress if args.progress else None)
    except RuntimeError as e:  # e.g. hooks mode before B-04
        print(f"error: {e}", file=sys.stderr)
        return 2
    if args.mode == "orchestrator":
        report.config["orchestrator"] = args.orchestrator or replay.DEFAULT_ORCHESTRATOR
    if llm_stats is not None:
        report.config["llm_fake"] = args.llm_fake
    print(replay.format_report(report, max_failures=None if args.all_failures else 25))
    if llm_stats is not None:
        from eval import llm_fakes

        print(f"LLM fake '{args.llm_fake}': {llm_stats.requests} requests; LLMCall rows by result: {llm_fakes.summary()}")
    llm_short = (args.min_llm_requests is not None
                 and (llm_stats is None or llm_stats.requests < args.min_llm_requests))
    if llm_short:
        print(f"LLM requests below --min-llm-requests {args.min_llm_requests}: FAIL")
    failed, sets = report.gate_failures(), None
    if ci_sets:
        # Each set on its own too: the 64 extra cases must not hide behind the 300 gold ones.
        extra_ids = {c.id for c in extra}
        by_set = {"gold": [r.correct for r in report.results if r.case_id not in extra_ids],
                  "extra": [r.correct for r in report.results if r.case_id in extra_ids]}
        sets = {name: sum(ok) / len(ok) if ok else 0.0 for name, ok in by_set.items()}
        need = replay.THRESHOLDS["overall"]
        for name, acc in sets.items():
            print(f"CI set {name}: {sum(by_set[name])}/{len(by_set[name])} = {acc:.1%}   "
                  f"[{'PASS' if acc >= need else 'FAIL'} >= {need:.0%}]")
        failed += [f"set {name} {acc:.1%} < {need:.0%}" for name, acc in sets.items() if acc < need]
        print(f"CI RESULT: {'FAIL (' + '; '.join(failed) + ')' if failed else 'PASS'}")
    if not args.no_save:
        print(f"Results: {replay.save(report, args.out)}")
    if args.ci:
        s = report.summary()
        print(json.dumps({"passed": not failed and not llm_short, "overall": round(s["overall"], 4), "no_write": s["no_write"]["score"],
                          "must_reject_violations": s["must_reject_violations"], "double_bookings": s["double_bookings"],
                          "wrong_writes": s["wrong_writes"], "early_writes": s["early_writes"],
                          "false_claims": s["false_claims"], "guard_hits": s["guard_hits"], "failed": failed,
                          "cases": s["cases"], "wall_s": round(s["wall_s"], 1),
                          **({"sets": {k: round(v, 4) for k, v in sets.items()}} if sets else {})}))
    return 0 if not failed and not llm_short else 1


if __name__ == "__main__":
    sys.exit(main())
