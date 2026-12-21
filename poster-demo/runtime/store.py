"""Immutable versions with optimistic concurrency, backed by SQLite."""
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from uuid import uuid4

from workflow.contracts import DesignSpec, PageSpec, Review
from services.profiles import init as init_profiles
from workflow.engine import Version, dump


class StaleVersion(Exception):
    pass


class Store:
    def __init__(self, path=None):
        self.path = Path(path or os.getenv("POSTER_DB") or Path(__file__).resolve().parents[1] / ".local" / "posters.sqlite")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db:
            init_profiles(db)
            db.executescript("""
                CREATE TABLE IF NOT EXISTS album_pages(project TEXT, number INTEGER, page INTEGER, spec TEXT NOT NULL,
                    image TEXT NOT NULL, review TEXT NOT NULL, trace TEXT NOT NULL, PRIMARY KEY(project,number,page));
                CREATE TABLE IF NOT EXISTS projects(id TEXT PRIMARY KEY, original TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS showcase_owners(project TEXT PRIMARY KEY, owner TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS versions(project TEXT, number INTEGER, spec TEXT NOT NULL,
                    image TEXT NOT NULL, review TEXT NOT NULL, trace TEXT NOT NULL, PRIMARY KEY(project,number));
            """)

    @staticmethod
    def insert(db, project, number, v):
        db.execute("INSERT INTO versions VALUES(?,?,?,?,?,?)", (project, number, v.spec.model_dump_json(),
                   v.image, v.review.model_dump_json(), json.dumps(v.trace, ensure_ascii=False)))
        db.executemany("INSERT INTO album_pages VALUES(?,?,?,?,?,?,?)", [
            (project,number,p.spec.page_no,p.spec.model_dump_json(),p.image,p.review.model_dump_json(),json.dumps(p.trace,ensure_ascii=False))
            for p in v.details])

    def create(self, original, version, *, owner=""):
        with closing(sqlite3.connect(self.path)) as db, db:
            return self.create_in(db, original, version, owner=owner)

    def create_in(self, db, original, version, *, owner=""):
        private = owner.startswith("mall:") or version.spec.brief.shop_id == "douyin" or bool(getattr(version.spec,"ip_id",None))
        if private != bool(owner):
            raise ValueError("项目与橱窗身份不匹配")
        project = uuid4().hex
        if isinstance(original, list):
            original = json.dumps(original)
        db.execute("INSERT INTO projects VALUES(?,?)", (project, original))
        if owner:
            db.execute("INSERT INTO showcase_owners VALUES(?,?)", (project, owner))
        self.insert(db, project, 1, version)
        return project

    def get(self, project, number=None, *, owner=""):
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute("""SELECT p.original,v.number,v.spec,v.image,v.review,v.trace
                FROM projects p JOIN versions v ON p.id=v.project WHERE p.id=?
                AND NOT EXISTS (SELECT 1 FROM showcase_owners o WHERE o.project=p.id AND o.owner<>?)
                AND (? IS NULL OR v.number=?) ORDER BY v.number DESC LIMIT 1""",
                (project, owner, number, number)).fetchone()
            pages = [] if not row else db.execute("""SELECT spec,image,review,trace FROM album_pages
                WHERE project=? AND number=? ORDER BY page""",(project,row[1])).fetchall()
        if not row:
            raise KeyError("项目或版本不存在")
        original, number, spec, image, review, trace = row
        if original.startswith("["):
            original = json.loads(original)
        schema = PageSpec if "page_kind" in json.loads(spec) else DesignSpec
        details = [Version(PageSpec.model_validate_json(s),img,Review.model_validate_json(r),json.loads(t))
                   for s,img,r,t in pages]
        return original, number, Version(schema.model_validate_json(spec),image,Review.model_validate_json(review),
                                         json.loads(trace),details)

    def append(self, project, base, version):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            return self.append_in(db, project, base, version)

    def append_in(self, db, project, base, version):
        latest = db.execute("SELECT MAX(number) FROM versions WHERE project=?", (project,)).fetchone()[0]
        if latest != base:
            raise StaleVersion("版本已更新，请读取最新版本再修改")
        self.insert(db, project, base + 1, version)
        return base + 1


def public_version(project, number, version):
    def page(v,i):
        return {"spec":dump(v.spec),"review":dump(v.review),"trace":v.trace,
                "image":(f"/projects/{project}/versions/{number}/image"+(f"?page={i}" if i>1 else ""))
                        if v.image.startswith("data:") else v.image}
    result = {"id":project,"version":number,**page(version,1)}
    if isinstance(version.spec,PageSpec):
        result["details"] = [page(v,i) for i,v in enumerate(version.details,2)]
    return result
