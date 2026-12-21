"""Durable poster runs. Exactly one FastAPI process owns this SQLite queue."""

import json
import hashlib
import logging
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from copy import copy
from uuid import uuid4

import httpx
from fastapi import HTTPException
from openai import APIError
from pydantic import BaseModel, ValidationError

from workflow import campaign
from runtime import strategy
from pydantic import TypeAdapter
from workflow.contracts import Brief
from services import douyin
from services import profiles
from services.catalog import query_store
from workflow.contracts import CreateRequest, EditRequest, ProductFacts
from workflow.delegation import DelegationError
from workflow.imaging import ImageServiceError, ImageRejected
from runtime.store import StaleVersion

PUBLIC = """id, shop, kind, status, stage, error, project_id, result_version, updated_at,
            json_extract(strategy,'$.scene') AS scene, json_extract(strategy,'$.trace_id') AS trace_id,
            json_extract(strategy,'$.strategy_version') AS strategy_version,
            json_extract(strategy,'$.common_version') AS common_version,
            json_extract(strategy,'$.digest') AS strategy_digest, effective_digest, skill_applied,
            (SELECT count(*) FROM checkpoints c WHERE c.task_id=tasks.id) AS completed"""
UNKNOWN = "上次生图已发起，结果未确认。再次调用可能重复计费。"


def encode(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def digest(data):
    return hashlib.sha256(encode(data).encode()).hexdigest()


@contextmanager
def connection(path, *, write=False):
    with closing(sqlite3.connect(path, timeout=30)) as db, db:
        db.row_factory = sqlite3.Row
        if write:
            db.execute("BEGIN IMMEDIATE")
        yield db


class Journal:
    """Scoped to a single attempt. Late sibling writes cannot leak into a retry."""

    def __init__(self, path, task, attempt):
        self.path, self.task, self.attempt = path, task, attempt

    def read(self, key, schema):
        with connection(self.path) as db:
            row = db.execute(
                "SELECT output FROM checkpoints WHERE task_id=? AND node=?", (self.task, key)
            ).fetchone()
        if row:
            if issubclass(schema, BaseModel):
                return schema.model_validate_json(row[0])
            return json.loads(row[0])

    def start(self, stage, paid=False):
        with connection(self.path, write=True) as db:
            updated = db.execute(
                """UPDATE tasks SET stage=?,inflight=?,updated_at=CURRENT_TIMESTAMP
                WHERE id=? AND attempt=? AND status='RUNNING'""",
                (stage, paid, self.task, self.attempt),
            )
            if not updated.rowcount:
                raise StaleVersion("任务执行轮次已变更")

    def save(self, key, value):
        output = value.model_dump_json() if isinstance(value, BaseModel) else encode(value)
        with connection(self.path, write=True) as db:
            active = db.execute(
                """UPDATE tasks SET inflight=0,updated_at=CURRENT_TIMESTAMP
                WHERE id=? AND attempt=? AND status='RUNNING'""",
                (self.task, self.attempt),
            )
            if not active.rowcount:
                raise StaleVersion("任务执行轮次已变更")
            db.execute(
                "INSERT INTO checkpoints(task_id,node,output) VALUES(?,?,?)", (self.task, key, output)
            )

    def step(self, key, schema, run, *, paid=False):
        saved = self.read(key, schema)
        if saved is not None:
            return saved
        self.start(key, paid)
        result = run()
        self.save(key, result)
        return result


def runtime_components(agent):
    return [agent.image_tool.mode, getattr(agent.image_tool, "model", None),
            getattr(agent.image_tool, "provider", None), getattr(agent.agents, "model", "local"),
            bool(getattr(agent.image_tool, "vision", None))]


class TaskRunner:
    def __init__(self, agent, store, describe_error):
        self.agent, self.store, self.describe_error = agent, store, describe_error
        self.path = store.path
        runtime = runtime_components(agent)
        self.config = digest([*runtime, campaign.SKILLS])
        self.managed_config = digest(runtime)
        with connection(self.path) as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS tasks(
                    id TEXT PRIMARY KEY, owner TEXT NOT NULL, shop TEXT NOT NULL,
                    kind TEXT NOT NULL, fingerprint TEXT NOT NULL, config TEXT NOT NULL,
                    snapshot TEXT, status TEXT NOT NULL, stage TEXT NOT NULL DEFAULT '等待执行',
                    attempt INTEGER NOT NULL DEFAULT 0, inflight INTEGER NOT NULL DEFAULT 0,
                    error TEXT, project_id TEXT, result_version INTEGER,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
                CREATE INDEX IF NOT EXISTS task_lookup ON tasks(owner,fingerprint);
                CREATE INDEX IF NOT EXISTS task_shop ON tasks(owner,shop);
                CREATE TABLE IF NOT EXISTS task_keys(
                    owner TEXT, token TEXT, body_hash TEXT NOT NULL, task_id TEXT NOT NULL,
                    PRIMARY KEY(owner,token));
                CREATE TABLE IF NOT EXISTS checkpoints(
                    task_id TEXT, node TEXT, output TEXT NOT NULL, PRIMARY KEY(task_id,node));
            """
            )
            columns = {r[1] for r in db.execute("PRAGMA table_info(tasks)")}
            for field in ("strategy TEXT", "effective_digest TEXT", "skill_applied INTEGER", "input_digest TEXT"):
                if field.split()[0] not in columns:
                    db.execute("ALTER TABLE tasks ADD COLUMN " + field)
            db.execute("CREATE INDEX IF NOT EXISTS task_input ON tasks(owner,input_digest) WHERE strategy IS NOT NULL")
            db.execute(
                """UPDATE tasks SET status=CASE WHEN inflight THEN 'UNKNOWN' ELSE 'INTERRUPTED' END,
                       error=CASE WHEN inflight THEN ? ELSE '服务重启，已保留进度。' END,
                       updated_at=CURRENT_TIMESTAMP WHERE status IN ('PENDING','RUNNING')""",
                (UNKNOWN,),
            )
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="poster")

    def close(self):
        self.pool.shutdown(wait=True, cancel_futures=True)

    def get(self, owner, task):
        with connection(self.path) as db:
            row = db.execute(f"SELECT {PUBLIC} FROM tasks WHERE owner=? AND id=?", (owner, task)).fetchone()
        if not row:
            raise KeyError("task")
        return dict(row)

    def recent(self, owner, shop):
        with connection(self.path) as db:
            return [
                dict(r)
                for r in db.execute(
                    f"""SELECT {PUBLIC} FROM tasks WHERE owner=? AND shop=?
                ORDER BY updated_at DESC,rowid DESC LIMIT 30""",
                    (owner, shop),
                )
            ]

    @staticmethod
    def _lookup(db, owner, token, body_hash):
        row = db.execute(
            "SELECT task_id,body_hash FROM task_keys WHERE owner=? AND token=?", (owner, token)
        ).fetchone()
        if row and row["body_hash"] != body_hash:
            raise HTTPException(409, "同一个幂等键不能用于不同的请求")
        return row["task_id"] if row else None

    def submit(self, request, req, token, *, project=None, force=False, policy=None):
        owner = request.state.library
        kind = "edit" if project else "create"
        body_hash = digest([project, req.model_dump(mode="json"), force])
        with connection(self.path) as db:
            existing = self._lookup(db, owner, token, body_hash)
        if existing:
            with connection(self.path, write=True) as db:
                interrupted = db.execute(
                    "SELECT 1 FROM tasks WHERE id=? AND status='INTERRUPTED'", (existing,)
                ).fetchone()
                if interrupted:
                    self._queue(db, owner, existing, False)
            if interrupted:
                self.pool.submit(self._run, existing)
            return self.get(owner, existing)

        if project:
            _, latest, previous = self.store.get(project, owner=owner)
            shop = previous.spec.brief.shop_id
            snapshot = dict(project=project, request=req.model_dump(mode="json"))
        else:
            shop = req.brief.shop_id
            if shop in douyin.SOURCES:
                req, items, _ = douyin.prepare(request, req, self.agent.image_tool.mode == "live")
            else:
                items = query_store(req.brief)
            ip = profiles.load_ip(self.path, owner, req.ip_id)[0] if req.ip_id else None
            snapshot = dict(
                request=req.model_dump(mode="json", exclude={"product_image", "product_images"}),
                items=[p.model_dump(mode="json") for p in items],
                originals=self.agent.originals(req, items),
                ip=ip,
            )
        if policy is None:
            policy = strategy.resolve(previous.spec.brief if project else req.brief, owner)
        if project and policy:
            snapshot["brief"] = previous.spec.brief.model_dump(mode="json")
        config = self.managed_config if policy else self.config
        input_digest = digest([config, snapshot])
        effective = strategy.checksum(policy.bind(previous.spec if project else req)) if policy else None
        fingerprint = digest([input_digest, effective]) if policy else input_digest
        schedule = False
        with connection(self.path, write=True) as db:
            task = self._lookup(db, owner, token, body_hash)
            if task is None:
                row = db.execute(
                    """SELECT id,status FROM tasks WHERE owner=? AND fingerprint=?
                                    ORDER BY rowid DESC LIMIT 1""",
                    (owner, fingerprint),
                ).fetchone()
                if policy:
                    # A new version must not bypass the guard on an outstanding paid call.
                    row = db.execute("""SELECT id,status FROM tasks WHERE strategy IS NOT NULL AND owner=? AND input_digest=?
                                      AND (status='UNKNOWN' OR (? AND status IN ('RUNNING','PENDING'))) ORDER BY rowid DESC LIMIT 1""",
                                     (owner, input_digest, force)).fetchone() or row
                if row and (not force or row["status"] in ("PENDING", "RUNNING", "UNKNOWN")):
                    task = row["id"]
                    if row["status"] == "INTERRUPTED":
                        schedule = self._queue(db, owner, task, False)
                else:
                    if project and latest != req.base_version:
                        raise StaleVersion("版本已更新，请读取最新版本再修改")
                    task = uuid4().hex
                    db.execute(
                        """INSERT INTO tasks(id,owner,shop,kind,fingerprint,config,snapshot,status,project_id,
                                  strategy,effective_digest,skill_applied,input_digest)
                               VALUES(?,?,?,?,?,?,?,'PENDING',?,?,?,?,?)""",
                        (task, owner, shop, kind, fingerprint, config, encode(snapshot), project,
                         policy.model_dump_json() if policy else None, effective,
                         int(not project and req.use_ecom_skills is not False) if policy else None, input_digest),
                    )
                    schedule = True
                db.execute("INSERT INTO task_keys VALUES(?,?,?,?)", (owner, token, body_hash, task))
        if schedule:
            self.pool.submit(self._run, task)
        return self.get(owner, task)

    def _queue(self, db, owner, task, confirm):
        row = db.execute("SELECT status,config,strategy FROM tasks WHERE owner=? AND id=?", (owner, task)).fetchone()
        if not row:
            raise KeyError("task")
        if row["status"] in ("PENDING", "RUNNING", "SUCCEEDED"):
            return False
        if row["config"] != (self.managed_config if row["strategy"] else self.config):
            raise HTTPException(409, "模型或视觉规则已变更，请重新生成。")
        if row["status"] == "UNKNOWN" and not confirm:
            raise HTTPException(409, UNKNOWN)
        db.execute(
            """UPDATE tasks SET status='PENDING',error=NULL,stage='等待续跑',
                      updated_at=CURRENT_TIMESTAMP WHERE id=?""",
            (task,),
        )
        return True

    def resume(self, owner, task, confirm=False):
        with connection(self.path, write=True) as db:
            schedule = self._queue(db, owner, task, confirm)
        if schedule:
            self.pool.submit(self._run, task)
        return self.get(owner, task)

    def _run(self, task):
        with connection(self.path, write=True) as db:
            if not db.execute(
                """UPDATE tasks SET status='RUNNING',attempt=attempt+1,stage='恢复输入',
                    inflight=0,updated_at=CURRENT_TIMESTAMP WHERE id=? AND status='PENDING'""",
                (task,),
            ).rowcount:
                return
            row = db.execute("SELECT owner,kind,snapshot,attempt,strategy,effective_digest FROM tasks WHERE id=?", (task,)).fetchone()
        try:
            bound = None
            if row["strategy"]:
                policy = strategy.Snapshot.model_validate_json(row["strategy"])
                data = json.loads(row["snapshot"])
                bound = (policy.bind_brief(TypeAdapter(Brief).validate_python(data["brief"])) if row["kind"] == "edit"
                         else policy.bind(CreateRequest.model_validate(data["request"])))
                if policy.owner != row["owner"] or strategy.checksum(bound) != row["effective_digest"]:
                    raise ValueError("任务策略快照不一致")
            elif strategy.managed():
                raise ValueError("旧任务没有已发布的策略快照，请新建任务。")
            token = strategy.current.set(bound)
            try:
                self._execute(task, row)
            finally:
                strategy.current.reset(token)
        except Exception as exc:
            with connection(self.path, write=True) as db:
                inflight = db.execute("SELECT inflight FROM tasks WHERE id=?", (task,)).fetchone()[0]
                uncertain = inflight and not isinstance(exc, ImageRejected)
                if isinstance(exc, (httpx.HTTPError, APIError)):
                    message = self.describe_error(exc)
                elif isinstance(exc, (ImageServiceError, DelegationError, StaleVersion)):
                    message = str(exc)[:400]
                elif isinstance(exc, KeyError):
                    message = "原作品或个人 IP 已不存在，请重新选择。"
                elif isinstance(exc, ValueError) and not isinstance(exc, ValidationError):
                    message = str(exc)[:400]
                else:
                    message = "任务未完成，请核对输入或重新生成。"
                status = "UNKNOWN" if uncertain else "FAILED"
                if uncertain:
                    message = UNKNOWN + " " + message
                logging.getLogger(__name__).warning(
                    "poster task=%s status=%s error=%s", task, status, type(exc).__name__
                )
                db.execute(
                    """UPDATE tasks SET status=?,error=?,updated_at=CURRENT_TIMESTAMP
                    WHERE id=? AND status='RUNNING' AND attempt=?""",
                    (status, message, task, row["attempt"]),
                )

    def _execute(self, task, row):
        # The graph is shared; the journal and every checkpoint key belong to this run only.
        agent = copy(self.agent)
        agent.journal = Journal(self.path, task, row["attempt"])
        owner = row["owner"]
        data = json.loads(row["snapshot"])
        if row["kind"] == "edit":
            req = EditRequest.model_validate(data["request"])
            project = data["project"]
            originals, latest, previous = self.store.get(project, owner=owner)
            if latest != req.base_version:
                raise StaleVersion("作品已更新，旧任务不可覆盖新版本。")
            version = agent.edit(previous, originals, req)
        else:
            req = CreateRequest.model_validate(data["request"])
            items = [ProductFacts.model_validate(i) for i in data["items"]]
            ip = profiles.load_ip(self.path, owner, req.ip_id) if req.ip_id else None
            if ip and ip[0] != data["ip"]:
                raise StaleVersion("个人 IP 已更新，请重新生成。")
            showcase = items if req.brief.shop_id in douyin.SOURCES else None
            version, originals = agent.generate(
                req, showcase_items=showcase, ip_data=ip, prepared=(items, data["originals"])
            )
        if row["strategy"]:
            policy = strategy.Snapshot.model_validate_json(row["strategy"])
            marker = dict(scene=policy.scene, version=policy.strategy_version,
                          common_version=policy.common_version,
                          trace_id=policy.trace_id, effective_digest=row["effective_digest"])
            # A detail-only revision reuses the original cover and its trace.
            for page in (version, *version.details):
                if row["kind"] != "edit" or all(page.trace is not p.trace for p in (previous, *previous.details)):
                    page.trace[0]["strategy"] = marker
        # A crash cannot commit a version without also recording its task result.
        with connection(self.path, write=True) as db:
            if row["kind"] == "edit":
                number = self.store.append_in(db, project, req.base_version, version)
            else:
                private = owner.startswith("mall:") or req.brief.shop_id == "douyin" or bool(req.ip_id)
                project = self.store.create_in(db, originals, version, owner=owner if private else "")
                number = 1
            db.execute(
                """UPDATE tasks SET status='SUCCEEDED',stage='已完成',project_id=?,result_version=?,
                          snapshot=NULL,updated_at=CURRENT_TIMESTAMP WHERE id=?""",
                (project, number, task),
            )
            # The immutable version now contains the trace and images. Keep only node markers.
            db.execute("UPDATE checkpoints SET output='null' WHERE task_id=?", (task,))
