"""Run: python -m uvicorn app:app --host 127.0.0.1 --port 8811"""
import logging
from contextlib import asynccontextmanager
import os
import secrets
from services import profiles
from services import ip_vision
from workflow import campaign
from workflow.contracts import CampaignPlan, CAMPAIGN_OUTPUTS, PageSpec, MAX_PRODUCTS
from functools import lru_cache
from threading import Lock

import httpx
from openai import APIConnectionError, APIError, APITimeoutError
from dotenv import load_dotenv
from runtime import strategy
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.staticfiles import StaticFiles
from pathlib import Path
from fastapi.responses import FileResponse, JSONResponse, Response

from services import douyin
from cover_eval.web import router as evaluation_router
from services.catalog import CatalogUnavailable, catalog_source, list_catalog, mall_products, product_file
from workflow.contracts import ArtReview, MULTI_OUTPUTS, MULTI_PATCHES, PATCHES, CreateRequest, EditRequest, PatchReview
from workflow.delegation import DelegationError, WORKERS
from workflow.engine import PosterAgent
from workflow.imaging import ImageServiceError, RemoteImageTool, TraceImageTool, decode_image
from runtime.store import StaleVersion, Store, public_version
from runtime.tasks import TaskRunner
from services import mall_bridge
from workflow.workers import ECOM_RULES, LocalAgents, ModelAgents, ROLES

load_dotenv(Path(__file__).with_name(".env"))


@asynccontextmanager
async def lifespan(app):
    app.state.runner = TaskRunner(*services(), upstream_detail)
    try:
        yield
    finally:
        app.state.runner.close()


app = FastAPI(title="商家海报 Agent", version="0.1", lifespan=lifespan)
WEB = Path(__file__).with_name("web") / "dist"
WEB_READY = (WEB / "index.html").is_file() and (WEB / "assets").is_dir()
if WEB_READY:
    app.mount("/assets", StaticFiles(directory=WEB / "assets"), name="web-assets")
app.mount("/static", StaticFiles(directory=Path(__file__).with_name("static")), name="static")
app.include_router(mall_bridge.internal)

app.include_router(douyin.router)
app.include_router(evaluation_router)
app.include_router(profiles.routes(lambda: services()[1].path))
_startup_lock = Lock()


@app.middleware("http")
async def protect_private_responses(request, call_next):
    cookie = request.cookies.get("poster_library")
    library = cookie or secrets.token_hex(24)
    request.state.library = douyin.owner(request) or "browser:"+library
    response = await call_next(request)
    if not cookie and request.url.path.startswith(("/ips", "/tasks", "/projects", "/dev/eval")):
        response.set_cookie("poster_library",library,httponly=True,samesite="strict",max_age=31536000,
                            secure=request.url.scheme=="https")
    if request.url.path.startswith(("/internal/poster", "/douyin", "/projects", "/ips", "/tasks", "/dev/eval")):
        response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


def services():
    # lru_cache alone can build two graphs on concurrent cold requests.
    with _startup_lock:
        return _services()


@lru_cache
def _services():
    return build_agent(), Store()


def build_agent():
    am, im = os.getenv("POSTER_AGENT_MODE", "local"), os.getenv("POSTER_IMAGE_MODE", "trace")
    if am not in ("local", "model") or im not in ("trace", "live"):
        raise ValueError("请检查 POSTER_AGENT_MODE / POSTER_IMAGE_MODE")
    agents = LocalAgents() if am == "local" else ModelAgents()
    vision = agents if am == "model" and os.getenv("POSTER_VISION_REVIEW", "1") == "1" else None
    images = TraceImageTool() if im == "trace" else RemoteImageTool(vision)
    return PosterAgent(agents, images)


@app.exception_handler(strategy.PolicyUnavailable)
@app.exception_handler(ip_vision.CheckUnavailable)
@app.exception_handler(CatalogUnavailable)
def catalog_error(request, exc):
    return JSONResponse(status_code=503, content={"detail": str(exc)})


@app.exception_handler(ValueError)
def bad_input(request, exc):
    return JSONResponse(status_code=422, content={"detail": str(exc)[:600]})


@app.exception_handler(KeyError)
def missing(request, exc):
    return JSONResponse(status_code=404, content={"detail": "未找到所请求的数据"})


@app.exception_handler(StaleVersion)
def conflict(request, exc):
    return JSONResponse(status_code=409, content={"detail": str(exc)})


@app.exception_handler(APIError)
@app.exception_handler(httpx.HTTPError)
def upstream(request, exc):
    return JSONResponse(status_code=502, content={"detail": upstream_detail(exc)})


def upstream_detail(exc):
    code = getattr(exc, "status_code", None) or getattr(getattr(exc, "response", None), "status_code", None)
    try:
        url = getattr(getattr(exc, "request", None), "url", None)
    except RuntimeError:  # httpx may raise before attaching a request
        url = None
    provider = {"api.deepseek.com": "DeepSeek", "ark.cn-beijing.volces.com": "火山方舟"}.get(
        getattr(url, "host", None), "上游服务")
    stage = getattr(exc, "poster_stage", "模型请求")
    issue = {
        400: "请求参数或消息格式不符合接口要求。", 401: "模型鉴权失败，请检查模型密钥。",
        402: "模型服务余额不足。", 403: "当前账号无权调用该服务。",
        404: "请检查模型名称与服务地址。", 429: "服务限流或用量受限，请检查配额。",
    }.get(code, "服务请求失败。")
    if isinstance(exc, (httpx.TimeoutException, APITimeoutError)):
        issue = "请求超时，请检查网络和服务状态。"
    elif isinstance(exc, (httpx.TransportError, APIConnectionError)):
        issue = "连接异常，请检查网络和服务地址。"
    elif code == 400 and "tool_call_id" in str(exc):
        issue = "工具调用与回执未配对，请检查重试消息。"
    status = f"HTTP {code}" if code else type(exc).__name__
    detail = f"{provider} · {stage}（{status}）{issue}"
    logging.getLogger(__name__).warning("%s", detail)
    return detail


@app.exception_handler(DelegationError)
@app.exception_handler(ImageServiceError)
def image_error(request, exc):
    return JSONResponse(status_code=502, content={"detail": str(exc)})


@app.get("/", include_in_schema=False)
def home():
    # Standalone preview has no Java gateway. The integrated demo runs through Vite.
    if WEB_READY:
        html = (WEB / "index.html").read_text(encoding="utf-8")
        return Response(html.replace("<head>", '<head><meta name="standalone">'), media_type="text/html")
    return FileResponse(Path(__file__).with_name("static") / "index.html")


@app.get("/mode")
def mode():
    am, im = os.getenv("POSTER_AGENT_MODE", "local"), os.getenv("POSTER_IMAGE_MODE", "trace")
    return {"agent": am, "image": im, "text_model": os.getenv("POSTER_TEXT_MODEL") if am == "model" else None,
            "vision_review": am == "model" and im == "live" and os.getenv("POSTER_VISION_REVIEW", "1") == "1",
            "image_model": os.getenv("POSTER_IMAGE_MODEL"),
            "catalog": catalog_source(), "max_products": MAX_PRODUCTS, "ecom_rules": dict.fromkeys(ECOM_RULES, "使用当前生效的通用策略") if strategy.managed() else ECOM_RULES,
            "album_rules":dict.fromkeys(campaign.SKILLS, True) if strategy.managed() else campaign.SKILLS, "ip_vision": ip_vision.enabled()}


@app.get("/catalog")
def catalog(shop_id: str = "digital"):
    return list_catalog(shop_id)


@app.get("/shops/{shop_id}/products/{product_id}/image")
def preview_product(shop_id: str, product_id: str):
    if catalog_source() != "mysql":
        raise HTTPException(404, "示例目录不含商品原图")
    path, mime = product_file(mall_products(shop_id, [product_id])[0].image_ref)
    return FileResponse(path, media_type=mime)


@app.get("/schemas")
def schemas():
    return {"input": CreateRequest.model_json_schema(), "planning":CampaignPlan.model_json_schema(),
        "album_workers":{k:s.model_json_schema() for k,s in CAMPAIGN_OUTPUTS.items()},
        "page":PageSpec.model_json_schema(), "workers": {
        r: ROLES[r][0].model_json_schema() for r in WORKERS},
        "patches": {r: schema.model_json_schema() for r, schema in PATCHES.items()},
        "multi_workers": {r: schema.model_json_schema() for r, schema in MULTI_OUTPUTS.items()},
        "multi_patches": {r: schema.model_json_schema() for r, schema in MULTI_PATCHES.items()},
        "art_review": ArtReview.model_json_schema(), "patch_review": PatchReview.model_json_schema()}


@app.post("/tasks", status_code=202)
def submit_task(req: CreateRequest, request: Request, force: bool = False,
                idempotency_key: str = Header(..., min_length=1, max_length=128)):
    return request.app.state.runner.submit(request, req, idempotency_key, force=force)


@app.post("/projects/{project}/tasks", status_code=202)
def submit_edit(project: str, req: EditRequest, request: Request,
                idempotency_key: str = Header(..., min_length=1, max_length=128)):
    return request.app.state.runner.submit(request, req, idempotency_key, project=project)


@app.get("/tasks")
def recent_tasks(shop: str, request: Request):
    return request.app.state.runner.recent(request.state.library, shop)


@app.get("/tasks/{task}")
def task_status(task: str, request: Request):
    return request.app.state.runner.get(request.state.library, task)


@app.post("/tasks/{task}/resume", status_code=202)
def resume_task(task: str, request: Request, confirm: bool = False):
    return request.app.state.runner.resume(request.state.library, task, confirm)


@app.post("/projects", status_code=201)
def create(req: CreateRequest, request: Request):
    items, owner = None, ""
    agent, store = services()
    ip_data = profiles.load_ip(store.path,request.state.library,req.ip_id) if req.ip_id else None
    if req.brief.shop_id in douyin.SOURCES:
        req, items, owner = douyin.prepare(request, req, os.getenv("POSTER_IMAGE_MODE") == "live")
    if ip_data:
        owner = request.state.library
    with strategy.session(req, request.state.library):
        version, original = agent.generate(req, showcase_items=items, ip_data=ip_data)
    return public_version(store.create(original, version, owner=owner), 1, version)


@app.get("/projects/{project}")
def latest(project: str, request: Request):
    _, number, version = services()[1].get(project, owner=request.state.library)
    return public_version(project, number, version)


@app.post("/projects/{project}/compare", status_code=201)
def compare(project: str, request: Request):
    agent, store = services()
    owner = request.state.library
    original, _, first = store.get(project, 1, owner=owner)
    with strategy.session(first.spec, owner):
        other = agent.compare(project, first, original)
    return public_version(store.create(original, other, owner=owner if first.spec.brief.shop_id == "douyin" else ""), 1, other)


@app.post("/projects/{project}/edits")
def edit(project: str, req: EditRequest, request: Request):
    agent, store = services()
    original, base, previous = store.get(project, owner=request.state.library)
    if base != req.base_version:
        raise StaleVersion("版本已更新，请读取最新版本再修改")
    with strategy.session(previous.spec, request.state.library):
        version = agent.edit(previous, original, req)
    return public_version(project, store.append(project, base, version), version)


@app.get("/projects/{project}/versions/{number}")
def history(project: str, number: int, request: Request):
    _, _, version = services()[1].get(project, number, owner=request.state.library)
    return public_version(project, number, version)


@app.get("/projects/{project}/versions/{number}/image")
def image(project: str, number: int, request: Request, page:int=1):
    version = services()[1].get(project, number, owner=request.state.library)[2]
    if not 1<=page<=len(version.details)+1:
        raise KeyError("页码不存在")
    if page>1:
        version = version.details[page-2]
    if not version.image.startswith("data:"):
        raise HTTPException(404, "此版本只记录图像调用，没有生成图片")
    mime, binary = decode_image(version.image)
    return Response(binary, media_type=mime)
