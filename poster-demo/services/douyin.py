"""Douyin OAuth and showcase adapter. Single-process demo, credentials stay in memory."""
import base64
import hmac
import os
import secrets
import time
from dataclasses import dataclass, field
from decimal import Decimal
from threading import Lock
from urllib.parse import urlencode, urlsplit

import httpx
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse, RedirectResponse

from services.catalog import IMAGE_DIR, product_file, product_image
from workflow.contracts import ProductFacts

router = APIRouter(prefix="/douyin")
SCOPE = "alliance.kol.store_manage"
AUTHORIZE = "https://open.douyin.com/platform/oauth/connect/"
TOKEN = "https://open.douyin.com/oauth/access_token/"
LIST = "https://open.douyinec.com/alliance/kol/store/list/"
PAGE_SIZE = 20
SOURCES = {"douyin", "showcase-demo"}
COOKIE = "poster_sid"
STATE = "poster_oauth"
# Real OAuth never falls back to these samples, even on an empty or failed response.
SAMPLES = {
    "101": ("乐事黄瓜味薯片 70g", 690, "snack-lays-cucumber-70.jpg"),
    "102": ("大白兔奶糖 227g", 2390, "snack-white-rabbit-227.png"),
    "103": ("旺旺仙贝 112g", 1090, "snack-senbei-112.jpg"),
    "104": ("旺旺雪饼 150g", 1290, "snack-shelly-150.jpg"),
    "105": ("格力高百奇巧克力棒 55g", 890, "snack-pocky-55.jpg"),
}


@dataclass(frozen=True)
class Item:
    pid: str
    title: str
    price: str | None
    cover: str
    page: int

    def facts(self, source):
        return ProductFacts(product_id=self.pid, name=self.title, category="橱窗商品",
                            specs=[self.title], image_ref=f"{source}://{self.pid}",
                            selling_price_yuan=self.price)


@dataclass
class Session:
    expires: float
    owner: str
    open_id: str = field(repr=False)
    token: str = field(repr=False)
    items: dict[str, Item] = field(default_factory=dict, repr=False)
    lock: Lock = field(default_factory=Lock, repr=False)


_sessions: dict[str, Session] = {}
_pending: dict[str, float] = {}
_lock = Lock()


def config():
    return tuple(os.getenv("DOUYIN_" + key, "").strip() for key in
                 ("CLIENT_KEY", "CLIENT_SECRET", "REDIRECT_URI"))


def config_problem():
    key, secret, redirect = config()
    if not all((key, secret, redirect)):
        return "尚未配置抖音应用。需要应用的 Client Key、Client Secret 和 HTTPS 回调地址。"
    try:
        u = urlsplit(redirect)
        if (u.scheme == "https" and u.hostname and not u.username and not u.query
                and not u.fragment and u.path == "/douyin/callback"):
            return ""
    except ValueError:
        pass
    return "抖音回调地址须为本站 HTTPS 地址，路径为 /douyin/callback。"


def _prune():
    now = time.monotonic()
    for key in [k for k, v in _pending.items() if v <= now]:
        del _pending[key]
    for key in [k for k, v in _sessions.items() if v.expires <= now]:
        del _sessions[key]


def session(request, required=False):
    with _lock:
        _prune()
        current = _sessions.get(request.cookies.get(COOKIE))
    if required and not current:
        raise HTTPException(401, "请先授权抖音橱窗，授权过期后请重新连接。")
    return current


def owner(request):
    current = session(request)
    return current.owner if current else ""


@router.get("/status")
def status(request: Request):
    who = owner(request)
    return {"problem": config_problem(), "connected": bool(who), "profile": who[:16]}


@router.get("/authorize")
def authorize(request: Request):
    problem = config_problem()
    if problem:
        raise HTTPException(503, problem)
    key, _, redirect = config()
    if request.url.netloc.lower() != urlsplit(redirect).netloc.lower() or request.url.scheme != "https":
        raise HTTPException(400, "请从已登记回调地址的 HTTPS 域名打开工作台再授权。")
    state = secrets.token_urlsafe(32)
    with _lock:
        _prune()
        _pending.pop(request.cookies.get(STATE), None)
        _pending[state] = time.monotonic() + 600
    url = AUTHORIZE + "?" + urlencode(dict(client_key=key, response_type="code",
                                         scope=SCOPE, redirect_uri=redirect, state=state))
    response = RedirectResponse(url, 303)
    response.set_cookie(STATE, state, max_age=600, httponly=True, secure=True, samesite="lax")
    return response


def _post(url, **kwargs):
    try:
        response = httpx.post(url, timeout=12, **kwargs)
        response.raise_for_status()
        payload = response.json()
    except (httpx.HTTPError, ValueError):
        raise HTTPException(502, "抖音服务请求失败，请稍后重试。") from None
    if not isinstance(payload, dict):
        raise HTTPException(502, "抖音响应格式异常。")
    data = payload.get("data")
    if not isinstance(data, dict):
        data = {}
    extra = payload.get("extra")
    error = (data.get("error_code") or payload.get("error_code") or payload.get("error")
             or (extra.get("error_code") if isinstance(extra, dict) else None))
    if error and str(error) != "0":
        if str(error) in {"2190002", "2190008", "2190003"}:
            raise HTTPException(401, "抖音授权失效，请重新授权。")
        if str(error) in {"10004", "2190004", "28001018"}:
            raise HTTPException(403, f"应用缺少 {SCOPE} 权限。")
        code = str(error) if isinstance(error, int) else "未知"
        raise HTTPException(502, f"抖音请求失败（错误码 {code}），请检查应用权限及授权状态。")
    return data


@router.get("/callback")
def callback(request: Request, state: str = "", code: str = ""):
    cookie = request.cookies.get(STATE, "")
    if not state or not state.isascii() or not cookie.isascii() or not secrets.compare_digest(cookie, state):
        raise HTTPException(400, "授权校验失败，请在原浏览器重新授权。")
    with _lock:
        _prune()
        if _pending.pop(state, None) is None:
            raise HTTPException(400, "授权链接已使用或过期，请重新授权。")
    response = RedirectResponse("/", 303)
    response.delete_cookie(STATE, secure=True, httponly=True)
    if not code:
        response.headers["location"] = "/?oauth=cancel"
        return response
    key, secret, _ = config()
    try:
        data = _post(TOKEN, data=dict(client_key=key, client_secret=secret, code=code,
                                      grant_type="authorization_code"))
        if SCOPE not in str(data.get("scope", "")).replace(",", " ").split():
            response.headers["location"] = "/?oauth=scope"
            return response
        uid, token = data["open_id"], data["access_token"]
        ttl = min(7200, int(data["expires_in"]))
        if ttl <= 0 or not all(isinstance(v, str) and v.strip() for v in (uid, token)):
            raise ValueError()
    except (HTTPException, KeyError, ValueError, TypeError) as exc:
        response.headers["location"] = "/?oauth=scope" if getattr(exc, "status_code", 0) == 403 else "/?oauth=failed"
        return response
    sid = secrets.token_urlsafe(32)
    who = hmac.digest(secret.encode(), uid.encode(), "sha256").hex()
    with _lock:
        _sessions.pop(request.cookies.get(COOKIE), None)
        _sessions[sid] = Session(time.monotonic() + ttl, who, uid, token)
    response.set_cookie(COOKIE, sid, max_age=ttl, httponly=True, secure=True, samesite="lax")
    return response


@router.post("/disconnect")
def disconnect(request: Request):
    with _lock:
        _sessions.pop(request.cookies.get(COOKIE), None)
        _pending.pop(request.cookies.get(STATE), None)
    response = RedirectResponse("/", 303)
    for name in (COOKIE, STATE):
        response.delete_cookie(name, secure=True, httponly=True)
    return response


def _cover(value):
    # Only Douyin's image CDNs. Never forward a bearer token or follow redirects.
    try:
        u = urlsplit(value)
        if (u.scheme in ("http", "https") and u.hostname and not u.username and not u.password
                and u.port in (None, 443) and "\\" not in value
                and u.hostname.endswith((".ecombdimg.com", ".byteimg.com", ".douyinpic.com",
                                         ".pstatp.com"))):
            return u._replace(scheme="https").geturl()
    except (ValueError, AttributeError):
        pass
    return ""


def _page(current, page):
    if current is None:
        return {k: Item(k, title, f"{Decimal(price)/100:.2f}",
                        f"/douyin/sample/{k}" if (IMAGE_DIR / filename).is_file() else "", 1)
                for k, (title, price, filename) in SAMPLES.items()}, False
    data = _post(LIST, params={"open_id": current.open_id}, headers={"access-token": current.token},
                 json={"page": page, "page_size": PAGE_SIZE})
    rows = data.get("results")
    if rows is None and data.get("total") == 0:
        rows = []
    if not isinstance(rows, list):
        raise HTTPException(502, "抖音未返回橱窗商品列表。")
    items = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("hide_status") in (True, "true", "1"):
            continue
        pid, title = str(row.get("product_id", "")), row.get("title")
        if not (pid.isascii() and pid.isdecimal() and 0 < len(pid) <= 20 and isinstance(title, str)
                and 0 < len(title.strip()) <= 1000):
            continue
        cents = str(row.get("price", ""))
        price = (f"{Decimal(cents)/100:.2f}" if cents.isascii() and cents.isdecimal()
                 and len(cents) <= 15 and int(cents) > 0 else None)
        cover = row.get("cover")
        items[pid] = Item(pid, title.strip(), price, _cover(cover) if isinstance(cover, str) else "", page)
    total = data.get("total")
    more = page * PAGE_SIZE < total if isinstance(total, int) else len(rows) == PAGE_SIZE
    return items, more


@router.get("/sample/{pid}")
def sample_image(pid: str):
    if pid not in SAMPLES:
        raise HTTPException(404, "未知样品")
    path, mime = product_file(SAMPLES[pid][2])
    return FileResponse(path, media_type=mime)


@router.get("/products")
def products(request: Request, page: int = Query(1, ge=1), sample: bool = False):
    current = None if sample else session(request, required=True)
    items, more = _page(current, page)
    if current:
        with current.lock:
            current.items.update(items)
    return {"shop_id": "showcase-demo" if sample else "douyin", "campaigns": {}, "more": more,
            "products": {pid: {"name": i.title, "price": i.price, "image": i.cover}
                         for pid, i in items.items()}}


def _download(item):
    if not item.cover:
        raise HTTPException(422, "橱窗主图不可用，请为所选商品上传原图。")
    try:
        with httpx.stream("GET", item.cover, follow_redirects=False, timeout=12) as response:
            response.raise_for_status()
            mime = response.headers.get("content-type", "").split(";")[0].strip().lower()
            if mime not in ("image/jpeg", "image/png", "image/webp"):
                raise ValueError()
            binary = bytearray()
            for chunk in response.iter_bytes(65536):
                binary.extend(chunk)
                if len(binary) > 12_000_000:
                    raise ValueError()
        return f"data:{mime};base64," + base64.b64encode(binary).decode("ascii")
    except (httpx.HTTPError, ValueError):
        raise HTTPException(422, "橱窗主图读取失败，请上传原图后重试。") from None


def prepare(request, req, live):
    brief = req.brief
    if brief.poster_type == "promotion":
        raise HTTPException(422, "橱窗没有商城秒杀场次，请选择好物推荐。")
    if brief.shop_id == "douyin":
        current = session(request, required=True)
        with current.lock:
            selected = [current.items.get(pid) for pid in brief.selection]
        if not all(selected):
            raise HTTPException(422, "请选择已加载的本人橱窗商品。")
        # Recheck only selected pages. Reject changed prices before paying for model calls.
        pages = {i.page: None for i in selected}
        for page in pages:
            pages[page] = _page(current, page)[0]
        items = [pages[i.page].get(i.pid) for i in selected]
        if any(not new or (new.price, new.title) != (old.price, old.title)
               for new, old in zip(items, selected)):
            raise HTTPException(409, "橱窗商品或价格已变化，请刷新后重新选择。")
        who = current.owner
    else:
        samples, _ = _page(None, 1)
        items = [samples[pid] for pid in brief.selection]
        who = ""
    if live and not (req.product_image or req.product_images):
        originals = []
        for item in items:
            try:
                originals.append(_download(item) if who else product_image(SAMPLES[item.pid][2]))
            except HTTPException as exc:
                if req.output!="cover" or exc.status_code!=422:
                    raise
                originals.append("")
        req = req.model_copy(update={"product_images": originals})
    return req, [i.facts(brief.shop_id) for i in items], who
