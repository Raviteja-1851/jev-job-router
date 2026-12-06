"""Command-line entry for the Jev job-posting gate."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from typesafe_sdk import RetryPolicy, TypeSafeClient

from jev_router.apikey import read_api_key
from jev_router.config import Config, discover_config
from jev_router.ingest import is_excluded, load_exclusions, load_postings, load_resume, print_ids
from jev_router.report import print_table, rank_records, summarize
from jev_router.scoring import evaluate_posting


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Rank job postings with TypeSafe Jev.")
    parser.add_argument("input", nargs="*", help="JSON posting file(s), or stdin when omitted.")
    parser.add_argument(
        "--config",
        default=None,
        help="YAML config. Defaults to ./config.yaml, then ./config.example.yaml.",
    )
    parser.add_argument("--exclude", nargs="*", default=[], help="Application dump(s) to skip.")
    parser.add_argument(
        "--top", type=int, default=None, help="APPLY rows to print (default from config, 10)."
    )
    parser.add_argument(
        "--resume", default=None, help="Plain-text résumé path (default from config)."
    )
    parser.add_argument(
        "--h1b-dir", default=None, help="USCIS H-1B CSV directory (default from config)."
    )
    parser.add_argument(
        "--log", default=None, help="JSONL decision log path (default from config)."
    )
    parser.add_argument(
        "--print-ids", action="store_true", help="Print job ids and exit. No model calls."
    )
    parser.add_argument(
        "--precheck-only",
        action="store_true",
        help="Run deterministic gates only. No API key and no model calls.",
    )
    parser.add_argument(
        "--json", action="store_true", dest="as_json", help="Print the full ranked JSON."
    )
    parser.add_argument(
        "--jsonl", action="store_true", help="Print one ranked JSON object per line."
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    cfg: Config = discover_config(args.config)
    jobs = load_postings(args.input)
    if args.print_ids:
        return print_ids(jobs)
    if not jobs:
        print("No postings found in input.", file=sys.stderr)
        return 1

    exclude_keys, excl_meta = load_exclusions(args.exclude)
    pre_skip: dict[str, int] = {}
    to_score: list[dict] = []
    for job in jobs:
        if is_excluded(job, exclude_keys):
            pre_skip["already_applied"] = pre_skip.get("already_applied", 0) + 1
            continue
        if not (job.get("description") or "").strip():
            pre_skip["no_description"] = pre_skip.get("no_description", 0) + 1
            continue
        to_score.append(job)

    top = cfg.top_n if args.top is None else args.top
    if not to_score:
        totals = summarize([], pre_skip, cfg.input_usd_per_million)
        print_table([], totals, top, considered=len(jobs))
        print(
            "Nothing to score. Pass posting JSON that includes descriptions "
            "(use --print-ids on a recommendations file first).",
            file=sys.stderr,
        )
        return 1

    log_path = Path(args.log or cfg.log_path)
    h1b_dir = Path(args.h1b_dir or cfg.h1b_dir)
    records: list[dict] = []

    if args.precheck_only:
        for posting in to_score:
            records.append(
                evaluate_posting(
                    None,
                    posting,
                    "",
                    h1b_dir,
                    log_path,
                    excl_meta,
                    call_model=False,
                    config=cfg,
                )
            )
    else:
        key = read_api_key()
        if not key:
            print("TYPESAFE_API_KEY is not set.", file=sys.stderr)
            return 2
        resume = load_resume(Path(args.resume or cfg.resume_path), cfg.resume_word_limit)
        with TypeSafeClient(
            api_key=key, model=cfg.model, retry=RetryPolicy(max_retries=1)
        ) as client:
            for posting in to_score:
                record = evaluate_posting(
                    client,
                    posting,
                    resume,
                    h1b_dir,
                    log_path,
                    excl_meta,
                    call_model=True,
                    config=cfg,
                )
                records.append(record)
                if record.get("error") == "out_of_credits":
                    break

    ranked = rank_records(records)
    totals = summarize(ranked, pre_skip, cfg.input_usd_per_million)
    payload = {"ranked": ranked, "totals": totals, "considered": len(jobs)}
    if args.jsonl:
        for item in ranked:
            print(json.dumps(item, ensure_ascii=False))
        print(json.dumps({"totals": totals, "considered": len(jobs)}, ensure_ascii=False))
    elif args.as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print_table(ranked, totals, top, considered=len(jobs))
    return 0 if totals.get("error", 0) == 0 else 1
