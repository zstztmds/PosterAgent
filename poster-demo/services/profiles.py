"""Private reference library. Poster planning receives only metadata."""

import hashlib
import json
import sqlite3
from contextlib import closing
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Request, Response
from pydantic import Field

from services import ip_vision
from workflow.contracts import Contract, Text
from workflow.imaging import decode_image


class ProfileInput(Contract):
    name: str = Field(min_length=1, max_length=60)
    description: Text
    kind: Literal["人物", "宠物", "虚拟形象", "其他"]
    keep: list[Text] = Field(default_factory=list, max_length=12)
    uploads: list[str] = Field(default_factory=list, max_length=12)
    main: int = Field(default=0, ge=0, description="保留图在前、新图在后，主图下标从 0 开始")
    notes: dict[Text, str] = Field(default_factory=dict)
    revision: int = Field(default=0, ge=0)


def init(db):
    db.executescript(
        """
      CREATE TABLE IF NOT EXISTS ip_profiles(
        id TEXT PRIMARY KEY, owner TEXT NOT NULL, revision INTEGER NOT NULL, info TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS ip_photos(
        profile TEXT, id TEXT, data TEXT NOT NULL, PRIMARY KEY(profile,id));
    """
    )


def read_info(payload):
    info = json.loads(payload)
    for photo in info["photos"]:
        photo.pop("tags", None)
    return info


def profile(db, owner, key):
    row = db.execute("SELECT info FROM ip_profiles WHERE id=? AND owner=?", (key, owner)).fetchone()
    if row is None:
        raise KeyError("IP")
    return read_info(row[0])


def load_ip(path, owner, key):
    with closing(sqlite3.connect(path)) as db:
        db.execute("BEGIN")
        info = profile(db, owner, key)
        info.pop("verified", None)
        photos = dict(db.execute("SELECT id,data FROM ip_photos WHERE profile=?", (key,)))
    return info, photos


def save(path, owner, req, key=None):
    if not 1 <= len(req.keep) + len(req.uploads) <= 12 or req.main >= len(req.keep) + len(req.uploads):
        raise ValueError("请保留 1–12 张照片，并指定一张主图")
    if sum(map(len, req.uploads)) > 48_000_000:
        raise ValueError("本次上传过大，请分批添加照片")
    old = {}
    recheck = False
    if key:
        with closing(sqlite3.connect(path)) as db:
            prev = profile(db, owner, key)
        if prev["revision"] != req.revision:
            raise ValueError("IP 已更新，请刷新后重试")
        old = {i["id"]: i for i in prev["photos"]}
        recheck = prev["kind"] != req.kind or not prev.get("verified")
    else:
        key = uuid4().hex
    if not set(req.keep) <= old.keys() or len(set(req.keep)) != len(req.keep):
        raise ValueError("保留的照片无效")
    photos = [old[k] for k in req.keep]
    additions = {}
    pending = {}
    for data in req.uploads:
        if len(data) > 12_000_000:
            raise ValueError("单张 IP 图片请小于 8.5 MB")
        _, raw = decode_image(data)
        image_id = hashlib.sha256(raw).hexdigest()[:16]
        if any(p["id"] == image_id for p in photos):
            raise ValueError("请勿重复选择同一张照片")
        if image_id in old:
            photos.append(old[image_id])
        else:
            photos.append({"id": image_id, "note": ""})
            additions[image_id] = data
        pending[len(photos)] = raw
    if recheck and req.keep:
        with closing(sqlite3.connect(path)) as db:
            for number, photo_id in enumerate(req.keep, 1):
                row = db.execute(
                    "SELECT data FROM ip_photos WHERE profile=? AND id=?", (key, photo_id)
                ).fetchone()
                if not row:
                    raise ValueError("IP 已更新，请刷新后重试")
                pending[number] = decode_image(row[0])[1]

    # No transaction is held during the model call. A rejected batch never reaches the writes.
    if pending:
        ip_vision.validate_photos(dict(sorted(pending.items())), req.kind)
    for p in photos:
        if p["id"] in req.notes:
            p["note"] = req.notes[p["id"]].strip()[:240]
    info = dict(
        id=key,
        name=req.name,
        kind=req.kind,
        verified=True,
        description=req.description,
        revision=req.revision + 1,
        main_id=photos[req.main]["id"],
        photos=photos,
    )
    payload = json.dumps(info, ensure_ascii=False)
    with closing(sqlite3.connect(path)) as db, db:
        if old:
            if not db.execute(
                "UPDATE ip_profiles SET info=?,revision=revision+1 WHERE id=? AND owner=? AND revision=?",
                (payload, key, owner, req.revision),
            ).rowcount:
                raise ValueError("IP 已更新，请刷新后重试")
        else:
            db.execute("INSERT INTO ip_profiles VALUES(?,?,?,?)", (key, owner, info["revision"], payload))
        for removed in old.keys() - {p["id"] for p in photos}:
            db.execute("DELETE FROM ip_photos WHERE profile=? AND id=?", (key, removed))
        db.executemany("INSERT INTO ip_photos VALUES(?,?,?)", [(key, k, v) for k, v in additions.items()])
    return info


def routes(store_path):
    router = APIRouter(prefix="/ips")

    @router.get("")
    def listing(request: Request):
        with closing(sqlite3.connect(store_path())) as db:
            return [
                read_info(r[0])
                for r in db.execute(
                    "SELECT info FROM ip_profiles WHERE owner=? ORDER BY rowid DESC", (request.state.library,)
                )
            ]

    @router.post("", status_code=201)
    def create(req: ProfileInput, request: Request):
        return save(store_path(), request.state.library, req)

    @router.put("/{key}")
    def update(key: str, req: ProfileInput, request: Request):
        return save(store_path(), request.state.library, req, key)

    @router.delete("/{key}")
    def delete(key: str, request: Request):
        with closing(sqlite3.connect(store_path())) as db, db:
            if not db.execute(
                "DELETE FROM ip_profiles WHERE owner=? AND id=?", (request.state.library, key)
            ).rowcount:
                raise KeyError("IP")
            db.execute("DELETE FROM ip_photos WHERE profile=?", (key,))
        return {"deleted": True}

    @router.get("/{key}/photos/{photo}")
    def image(key: str, photo: str, request: Request):
        with closing(sqlite3.connect(store_path())) as db:
            row = db.execute(
                """SELECT data FROM ip_photos i JOIN ip_profiles p ON p.id=i.profile
                WHERE p.owner=? AND p.id=? AND i.id=?""",
                (request.state.library, key, photo),
            ).fetchone()
        if not row:
            raise KeyError("IP")
        mime, data = decode_image(row[0])
        return Response(data, media_type=mime)

    return router
