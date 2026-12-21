"""Store queries for the local mall and the standalone demonstration."""
import base64
import os
from pathlib import Path

import pymysql

from workflow.contracts import Brief, MarketFacts, ProductFacts, Promotion

PRODUCTS = {
    "nb32": {"name": "远岚 Air 14", "category": "笔记本", "specs": ["32GB 内存", "1TB 固态硬盘", "14 英寸屏幕"]},
    "h01": {"name": "岸声 Studio 耳机", "category": "耳机", "specs": ["主动降噪", "包耳式设计", "无线连接"]},
}
CAMPAIGNS = {
    "weekend": ("nb32", "周末数码专场", "5999", "2026-12-12 至 2026-12-13"),
    "audio": ("h01", "冬季听音节", "699", "2026-12-18 至 2026-12-20"),
}
MONTHLY = {"笔记本": ["多任务办公", "移动办公"], "耳机": ["通勤听音", "专注工作"],
           "休闲零食": ["下午茶", "追剧分享", "办公室囤货"],
           "海鲜水产": ["便捷烹饪", "家庭聚餐", "烧烤备菜"]}


CONFIG = Path(__file__).resolve().parents[1] / ".local" / "mall.cnf"
IMAGE_DIR = Path(__file__).resolve().parents[2] / "img" / "product"


class CatalogUnavailable(Exception):
    pass


def catalog_source():
    mode = os.getenv("POSTER_CATALOG", "mysql" if CONFIG.is_file() else "fixture")
    if mode not in ("mysql", "fixture"):
        raise CatalogUnavailable("请检查 POSTER_CATALOG 配置")
    return mode


def _select(sql, params=()):
    if not CONFIG.is_file():
        raise CatalogUnavailable("缺少 .local/mall.cnf 商城连接配置")
    try:
        with pymysql.connect(read_default_file=str(CONFIG), charset="utf8mb4",
                             connect_timeout=4, read_timeout=5,
                             cursorclass=pymysql.cursors.DictCursor) as conn, conn.cursor() as cursor:
            cursor.execute(sql, params)
            return cursor.fetchall()
    except pymysql.MySQLError as exc:
        raise CatalogUnavailable("商城查询失败，请检查 mall-mysql 服务和只读账号配置") from exc


# Use the same shop constraint for listing, campaign lookup and product details.
_PRODUCTS = """
    FROM pms_product p JOIN pms_category c ON p.category_id=c.id
    JOIN poster_shop_product sp ON sp.product_id=p.id
    JOIN poster_shop shop ON shop.id=sp.shop_id
"""
_AVAILABLE = """
    WHERE shop.id=%s AND c.is_deleted=0
      AND p.status=1 AND p.is_deleted=0
"""
_SESSIONS = """
    LEFT JOIN sms_seckill_session s ON s.product_id=p.id
        AND s.is_deleted=0 AND s.end_time>NOW() AND s.seckill_price>0
"""


def _period(row):
    return f"{row['start_time']:%Y-%m-%d %H:%M:%S} 至 {row['end_time']:%Y-%m-%d %H:%M:%S}"


def list_catalog(shop_id="digital"):
    if catalog_source() == "fixture":
        if shop_id != "digital":
            raise ValueError("未知店铺")
        keys = ("product_id", "name", "price", "period")
        return {"shop_id": shop_id, "shops": {"digital": "示例数码店"},
                "products": PRODUCTS, "campaigns": {k: dict(zip(keys, v)) for k, v in CAMPAIGNS.items()}}
    shops = {r["id"]: r["name"] for r in _select("SELECT id,name FROM poster_shop ORDER BY id")}
    if shop_id not in shops:
        raise ValueError("未知店铺")
    rows = _select("""
        SELECT p.id,p.name,p.price,p.detail,s.id AS session_id,s.start_time,s.end_time,s.seckill_price
    """ + _PRODUCTS + _SESSIONS + _AVAILABLE + " ORDER BY p.id,s.start_time", (shop_id,))
    products, campaigns = {}, {}
    for row in rows:
        pid = str(row["id"])
        products[pid] = {"name": row["name"], "price": str(row["price"]), "detail": row["detail"],
                         "image": f"/shops/{shop_id}/products/{pid}/image"}
        if row["session_id"] is not None:
            campaigns[str(row["session_id"])] = {
                "product_id": pid, "price": str(row["seckill_price"]), "period": _period(row),
                "name": f"{row['name']} · 秒杀 ¥{row['seckill_price']} · {row['start_time']:%m-%d %H:%M}",
            }
    return {"shop_id": shop_id, "shops": shops, "products": products, "campaigns": campaigns}


def mall_products(shop_id, keys, promotion=False):
    if any(not k.isascii() or not k.isdecimal() or len(k) > 10 for k in keys):
        raise ValueError("无效的商城商品或场次 ID")
    columns = """
        SELECT p.id,p.name,p.price,p.detail,c.name AS category,shop.name AS shop_name,
            (SELECT url FROM pms_product_img WHERE product_id=p.id AND is_deleted=0
             ORDER BY sort,id LIMIT 1) AS image_key
    """
    if promotion:
        columns += ",s.id AS session_id,s.start_time,s.end_time,s.seckill_price "
        sql = columns + _PRODUCTS + _SESSIONS + _AVAILABLE + " AND s.id IN "
    else:
        sql = columns + _PRODUCTS + _AVAILABLE + " AND p.id IN "
    rows = _select(sql + "(" + ",".join(["%s"] * len(keys)) + ")", (shop_id, *map(int, keys)))
    by_key = {str(r["session_id" if promotion else "id"]): r for r in rows}
    if set(by_key) != set(keys):
        raise ValueError("本店无此在售商品或有效场次，请刷新商品目录")
    return [_facts(by_key[k], promotion) for k in keys]


def _facts(row, promotion):
    specs = [part.strip() for part in (row["detail"] or "").split("；") if part.strip()]
    if not specs:
        raise ValueError("请先在商城补充商品详情")
    return ProductFacts(
        shop_name=row["shop_name"], product_id=str(row["id"]), name=row["name"], category=row["category"], specs=specs,
        image_ref=row["image_key"] or "upload-required", original_price_yuan=row["price"],
        campaign_name="限时秒杀" if promotion else "",
        offer_yuan=row.get("seckill_price"), period=_period(row) if promotion else "",
    )


def product_file(image_ref):
    path = (IMAGE_DIR / image_ref).resolve()
    mime = {".webp": "webp", ".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg"}.get(path.suffix.lower())
    if not mime or path.parent != IMAGE_DIR.resolve() or not path.is_file() or path.stat().st_size > 12_000_000:
        raise ValueError("缺少可用的商城原图，请手动上传商品图")
    return path, f"image/{mime}"


def product_image(image_ref):
    path, mime = product_file(image_ref)
    return f"data:{mime};base64," + base64.b64encode(path.read_bytes()).decode("ascii")


def query_store(brief: Brief) -> list[ProductFacts]:
    promotion = isinstance(brief, Promotion)
    if catalog_source() == "mysql":
        items = mall_products(brief.shop_id, brief.selection, promotion)
    elif brief.shop_id != "digital":
        raise ValueError("未知店铺")
    else:
        items = [_fixture_product(k, promotion) for k in brief.selection]
    if len({item.product_id for item in items}) != len(items):
        raise ValueError("每款商品只能选择一个促销场次")
    return items


def _fixture_product(key, promotion):
    campaign = {}
    if promotion:
        if key not in CAMPAIGNS:
            raise ValueError("未知活动 ID")
        pid, name, price, period = CAMPAIGNS[key]
        campaign = dict(campaign_name=name, offer_yuan=price, period=period)
    else:
        pid = key
    if pid not in PRODUCTS:
        raise ValueError("未知商品 ID")
    return ProductFacts(product_id=pid, image_ref=f"fixture://{pid}", **PRODUCTS[pid], **campaign)


def query_monthly_ranking(category: str) -> MarketFacts:
    return MarketFacts(category=category, month="2026-11", angles=MONTHLY.get(category, []),
                       source="模拟月榜摘要，用于演示；未采集真实排行")
