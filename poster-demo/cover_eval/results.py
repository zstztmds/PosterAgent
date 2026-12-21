"""Local evaluation history. Keep input facts and image hashes, never image bytes or credentials."""

from collections import Counter
from contextlib import closing
import json
import sqlite3
from statistics import mean
from uuid import uuid4

from .judge import WEIGHTS, validate_pair, verdict_for
from .samples import digest, encode, open_source, read_sample


def prepare(source, output, keys, pair, owner=""):
    if output == source or (output.exists() and output.samefile(source)):
        raise ValueError("评测库不能与作品库相同")
    width = 2 if pair else 1
    if not keys or len(keys) % width:
        raise ValueError("每组对照需要两张封面")
    with open_source(source) as db:
        samples = [read_sample(db, key, owner) for key in keys]
    groups = [samples[i : i + width] for i in range(0, len(samples), width)]
    if pair:
        for a, b in groups:
            validate_pair(a, b)
    if len({tuple(sorted(s.key for s in group)) for group in groups}) != len(groups):
        raise ValueError("同一批次含重复样本或重复对照组")
    return groups


def execute(output, run, groups, judge):
    for idx, group in enumerate(groups):
        try:
            review = judge.evaluate(*group)
        except ValueError as error:
            save(output, run, idx, error=str(error))
        else:
            save(output, run, idx, result=review)


DDL = """
CREATE TABLE IF NOT EXISTS eval_datasets (
    id TEXT PRIMARY KEY, manifest TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS eval_cases (
    id TEXT PRIMARY KEY, snapshot TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS eval_runs (
    id TEXT PRIMARY KEY, dataset_id TEXT NOT NULL, mode TEXT NOT NULL, config TEXT NOT NULL,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS eval_results (
    run_id TEXT NOT NULL, idx INTEGER NOT NULL, result TEXT, error TEXT,
    PRIMARY KEY(run_id,idx)
);
"""


def start(path, groups, mode, config):
    cases = {s.key: encode(s.snapshot()) for group in groups for s in group}
    manifest = encode([[digest(cases[s.key]) for s in group] for group in groups])
    dataset = digest(manifest)
    run = uuid4().hex
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript(DDL)
        db.executemany(
            "INSERT OR IGNORE INTO eval_cases VALUES (?,?)", [(digest(v), v) for v in cases.values()]
        )
        db.execute("INSERT OR IGNORE INTO eval_datasets VALUES (?,?)", (dataset, manifest))
        db.execute(
            "INSERT INTO eval_runs(id,dataset_id,mode,config) VALUES (?,?,?,?)",
            (run, dataset, mode, encode(config)),
        )
    return run


def save(path, run, index, *, result=None, error=None):
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "INSERT INTO eval_results VALUES (?,?,?,?)",
            (run, index, encode(result) if result else None, error),
        )


def report(path, run):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        row = db.execute(
            """SELECT r.mode,r.config,r.created_at,d.manifest FROM eval_runs r
            JOIN eval_datasets d ON r.dataset_id=d.id WHERE r.id=?""",
            (run,),
        ).fetchone()
        if not row:
            raise ValueError("未找到该评测批次")
        mode, config, created, manifest = row
        config = json.loads(config)
        rows = dict(
            (i, (data, error))
            for i, data, error in db.execute(
                "SELECT idx,result,error FROM eval_results WHERE run_id=?", (run,)
            )
        )
        cases = []
        votes = Counter()
        reviews = []
        for i, group in enumerate(json.loads(manifest)):
            samples = [
                json.loads(
                    db.execute("SELECT snapshot FROM eval_cases WHERE id=?", (key,)).fetchone()[0]
                )["sample"]
                for key in group
            ]
            data, error = rows.get(i, (None, "尚未完成"))
            if not data:
                cases.append(dict(samples=samples, error=error))
                continue
            result = json.loads(data)
            cases.append(dict(samples=samples, result=result))
            if mode == "compare":
                votes[dict(zip(samples, ("first", "second"))).get(result["winner"], "tie")] += 1
                reviews.extend(result["reviews"].values())
            else:
                reviews.append(result)
    # Apply the current decision rule to legacy reports without rewriting raw model outputs.
    for review in reviews:
        review.pop("uncertainties", None)
        review["verdict"] = verdict_for(review["score"], review["hard_errors"], config["thresholds"])
    summary = dict(
        planned=len(cases),
        successful=sum("result" in c for c in cases),
        failed=sum(bool(e) for _, e in rows.values()),
        unfinished=len(cases) - len(rows),
    )
    if reviews:
        summary.update(
            mean_score=round(mean(r["score"] for r in reviews), 2),
            pass_rate=round(mean(r["verdict"] == "通过" for r in reviews), 4),
            hard_error_rate=round(mean(bool(r["hard_errors"]) for r in reviews), 4),
            dimensions={k: round(mean(r["ratings"][k]["score"] for r in reviews), 2) for k in WEIGHTS},
            issues=dict(Counter(i["area"] for r in reviews for i in r["issues"])),
        )
    if votes:
        summary["pair_rates"] = {
            k: round(votes[k] / votes.total(), 4) for k in ("first", "second", "tie")
        }
    return dict(run=run, created=created, mode=mode, config=config, summary=summary, cases=cases)
