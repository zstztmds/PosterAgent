"""python -m cover_eval list | preview | run | compare | report"""

import argparse
import json
import os
from pathlib import Path
import sqlite3
import sys

from dotenv import load_dotenv
from . import results
from .judge import Judge
from .samples import available, open_source, read_sample

ROOT = Path(__file__).resolve().parent.parent


def show(value):
    print(json.dumps(value, ensure_ascii=False, indent=2), flush=True)


def main():
    load_dotenv(ROOT / ".env")
    parser = argparse.ArgumentParser(
        description="开发者离线封面评测。只有 run / compare 会调用多模态模型。"
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="列出真实封面").add_argument("--shop")
    for name, help_text in [
        ("preview", "核对样本，不联网"),
        ("run", "每张封面独立评审"),
        ("compare", "每两个相邻样本为一组盲评"),
    ]:
        sub.add_parser(name, help=help_text).add_argument("keys", nargs="+", metavar="ID@版本")
    sub.add_parser("report", help="读取已保存的评测结果").add_argument("run_id")
    args = parser.parse_args()
    source = Path(os.getenv("POSTER_DB") or ROOT / ".local/posters.sqlite").resolve()
    output = Path(os.getenv("POSTER_EVAL_DB") or ROOT / ".local/evaluation.sqlite").resolve()
    owner = os.getenv("POSTER_EVAL_OWNER", "")
    if args.command == "report":
        return show(results.report(output, args.run_id))
    if args.command in ("list", "preview"):
        with open_source(source) as db:
            if args.command == "list":
                return show(available(db, owner, args.shop))
            return show([read_sample(db, key, owner).snapshot() for key in args.keys])
    pair = args.command == "compare"
    groups = results.prepare(source, output, args.keys, pair, owner)
    judge = Judge()
    run = results.start(output, groups, args.command, judge.config(pair))
    print(f"评测批次 {run}，共 {len(groups)} 次模型请求", file=sys.stderr, flush=True)
    results.execute(output, run, groups, judge)
    report = results.report(output, run)
    show(report)
    if report["summary"]["failed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    try:
        main()
    except (sqlite3.Error, ValueError, OSError) as exc:
        sys.exit(f"评测未执行完成。{exc}")
