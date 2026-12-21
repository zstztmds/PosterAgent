"""Local developer UI. No user-facing generation calls or arbitrary outbound endpoints."""

from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
from threading import Lock
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import results
from .judge import Judge, WEIGHTS
from .samples import available, digest, open_source, read_sample

ROOT = Path(__file__).resolve().parent.parent
LOCAL = {"127.0.0.1", "::1", "localhost"}
lock = Lock()
active = {}


def local(request: Request):
    if not request.client or request.client.host not in LOCAL or request.url.hostname not in LOCAL:
        raise HTTPException(404)
    if request.method == "POST":
        origin = request.headers.get("origin")
        if (origin and origin != str(request.base_url).rstrip("/")) or request.headers.get(
            "x-cover-eval"
        ) != "1":
            raise HTTPException(403, "请在本机评测页发起请求")


router = APIRouter(prefix="/dev/eval", dependencies=[Depends(local)], include_in_schema=False)


def paths(request):
    source = request.app.state.runner.store.path.resolve()
    output = Path(os.getenv("POSTER_EVAL_DB") or ROOT / ".local/evaluation.sqlite").resolve()
    return source, output


def scope(request):
    return digest("eval:" + request.state.library)


def history(output, actor, run=None):
    if not output.is_file():
        return []
    with closing(sqlite3.connect(output.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='eval_runs'"
        ).fetchone():
            return []
        return [
            dict(r)
            for r in db.execute(
                """
            SELECT id,mode,created_at,json_extract(config,'$.model') AS model
            FROM eval_runs WHERE json_extract(config,'$.web_scope')=? AND (? IS NULL OR id=?)
            ORDER BY rowid DESC LIMIT 30""",
                (actor, run, run),
            )
        ]


@router.get("")
def page():
    return FileResponse(ROOT / "static" / "evaluation.html", headers={"X-Frame-Options": "DENY"})


EXAMPLES = ROOT / "datasets" / "market-12"


@router.get("/examples")
def examples():
    rows = json.loads((EXAMPLES / "questions.json").read_text(encoding="utf-8"))
    return [dict(id=r["id"], group=r["group"], question=r["question"], request=r["request"],
                 has_cover=(EXAMPLES / "cases" / r["id"] / "cover.png").is_file(),
                 products=[item["name"] for item in r["products"]]) for r in rows]


@router.get("/examples/{key}/cover")
def example_cover(key: str):
    if key not in {row["id"] for row in examples()}:
        raise HTTPException(404)
    image = EXAMPLES / "cases" / key / "cover.png"
    if not image.is_file():
        raise HTTPException(404)
    return FileResponse(image, media_type="image/png")


@router.get("/data")
def catalog(request: Request, private: bool = False):
    source, output = paths(request)
    actor = scope(request)
    with open_source(source) as db:
        items = available(db, request.state.library if private else "")
    try:
        model = Judge().model
    except ValueError:
        model = None
    return dict(
        samples=items,
        model=model,
        weights=WEIGHTS,
        history=history(output, actor),
        running=active.get(actor),
    )


@router.get("/sample/{key}")
def preview(key: str, request: Request, private: bool = False):
    source, _ = paths(request)
    with open_source(source) as db:
        sample = read_sample(db, key, request.state.library if private else "")
    return dict(brief=sample.brief, refs=len(sample.references))


class Submission(BaseModel):
    mode: Literal["run", "compare"]
    keys: list[str] = Field(min_length=1, max_length=20)
    private: bool = False


def process(actor, output, run, groups, judge):
    try:
        results.execute(output, run, groups, judge)
    finally:
        with lock:
            active.pop(actor, None)


@router.post("/runs", status_code=202)
def submit(body: Submission, request: Request, background: BackgroundTasks):
    source, output = paths(request)
    judge = Judge()
    actor = scope(request)
    pair = body.mode == "compare"
    groups = results.prepare(
        source, output, body.keys, pair, request.state.library if body.private else ""
    )
    with lock:
        if actor in active:
            raise HTTPException(409, "已有评测进行中，请查看评测记录")
        run = results.start(output, groups, body.mode, dict(judge.config(pair), web_scope=actor))
        active[actor] = run
    background.add_task(process, actor, output, run, groups, judge)
    return {"id": run}


@router.get("/runs/{run}")
def read_report(run: str, request: Request, v: int = 1):
    _, output = paths(request)
    actor = scope(request)
    if not history(output, actor, run):
        raise HTTPException(404, "未找到该评测记录")
    running = active.get(actor) == run
    data = results.report(output, run)
    data["config"].pop("web_scope", None)
    # Already-open v1 tabs iterate this field while polling. Never send old review notes.
    if v == 1:
        for case in data["cases"]:
            result = case.get("result")
            if result is None:
                continue
            reviews = result["reviews"].values() if data["mode"] == "compare" else [result]
            for review in reviews:
                review["uncertainties"] = []
    return dict(data, running=running)
