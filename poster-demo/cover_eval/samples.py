"""Read only saved covers. No generation graph, prompts, or live product lookup."""

from contextlib import closing, contextmanager
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import sqlite3

from workflow.imaging import decode_image


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


@contextmanager
def open_source(path: Path):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        yield db


# Private projects require an explicit matching owner. No unscoped private listing.
VISIBLE = """
    FROM versions v LEFT JOIN showcase_owners o ON o.project=v.project
    WHERE (o.owner=:owner OR (o.owner IS NULL AND json_extract(v.spec,'$.ip_id') IS NULL
              AND coalesce(json_extract(v.spec,'$.brief.shop_id'),'') != 'douyin'))
      AND json_extract(v.spec,'$.page_kind')='cover' AND v.image LIKE 'data:image/%'
"""


def available(db, owner="", shop=None):
    sql = (
        """SELECT v.project||'@'||v.number AS sample, json_extract(v.spec,'$.brief.shop_id') AS shop,
        json_extract(v.spec,'$.brief.poster_type') AS activity,
        json_extract(v.spec,'$.ip_id') IS NOT NULL AS has_ip,
        json_extract(v.spec,'$.facts[0].shop_name') AS shop_name,
        json_extract(v.spec,'$.copy.headline') AS title"""
        + VISIBLE
    )
    return [
        dict(row)
        for row in db.execute(
            sql + " AND (:shop IS NULL OR shop=:shop) ORDER BY v.rowid DESC",
            dict(owner=owner or None, shop=shop),
        )
    ]


@dataclass(frozen=True)
class Sample:
    key: str
    brief: dict
    cover: str
    references: tuple[str, ...]

    def snapshot(self):
        return dict(
            sample=self.key,
            brief=self.brief,
            cover_sha256=digest(self.cover),
            reference_hashes=[digest(s) for s in self.references],
        )


def read_sample(db, key, owner=""):
    if not re.fullmatch(r"[a-f0-9]{32}@[1-9][0-9]{0,8}", key):
        raise ValueError("样本格式应为 32 位作品 ID@版本号")
    project, number = key.split("@")
    row = db.execute(
        "SELECT v.image,v.spec " + VISIBLE + " AND v.project=:project AND v.number=:number",
        dict(owner=owner or None, project=project, number=number),
    ).fetchone()
    if not row:
        raise ValueError(f"{key} 没有可访问的真实封面")
    spec = json.loads(row["spec"])
    decode_image(row["image"])

    # Detail-only edits copy the old cover trace verbatim. Check the image too so
    # genuine repeated feedback on a newly rendered cover remains visible.
    history = db.execute(
        """
        SELECT v.number,v.trace FROM versions v LEFT JOIN versions p
            ON p.project=v.project AND p.number=v.number-1
        WHERE v.project=? AND v.number<=? AND (v.number=1 OR v.trace IS NOT p.trace OR v.image IS NOT p.image)
        ORDER BY v.number""",
        (project, int(number)),
    )
    preference, changes = "", []
    for version, trace in history:
        for event in json.loads(trace):
            if version == 1 and event.get("parent") == "first":
                preference = event.get("preference", "")
            if event.get("parent") == "revision" and event.get("source") == "user":
                changes.append(event["feedback"])

    refs = []
    if spec.get("ip_id"):
        if not spec.get("ip_refs"):
            raise ValueError("缺少历史 IP 参考图，不能核验该封面")
        for photo_id in spec["ip_refs"]:
            photo = db.execute(
                """SELECT p.data FROM ip_photos p JOIN ip_profiles i ON i.id=p.profile
                WHERE p.profile=? AND i.owner=? AND p.id=?""",
                (spec["ip_id"], owner, photo_id),
            ).fetchone()
            if not photo:
                raise ValueError("历史 IP 参考图已删除或无权读取")
            decode_image(photo[0])
            refs.append(photo[0])

    activity = {
        k: v
        for k, v in spec["brief"].items()
        if k in ("poster_type", "brand_theme", "holiday", "launch_date")
    }
    fields = {
        "product_id",
        "name",
        "shop_name",
        "category",
        "specs",
        "original_price_yuan",
        "selling_price_yuan",
        "campaign_name",
        "offer_yuan",
        "period",
    }
    products = [
        {k: v for k, v in p.items() if k in fields and v not in (None, "")} for p in spec["facts"]
    ]
    brief = dict(
        activity=activity,
        products=products,
        preference=preference,
        cover_edits=changes,
        ip_required=bool(refs),
    )
    return Sample(key, brief, row["image"], tuple(refs))
