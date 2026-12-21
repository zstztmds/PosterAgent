"""Internal task API for authenticated Java requests."""
import os
import re
import secrets

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict

from workflow.contracts import CreateRequest
from workflow.imaging import decode_image
from runtime.strategy import Strategy


def authenticate(x_poster_token: str = Header("")):
    secret = os.getenv("POSTER_SERVICE_TOKEN", "")
    if len(secret) < 32 or not secrets.compare_digest(secret.encode(), x_poster_token.encode()):
        raise HTTPException(403, "未授权的商城调用")


internal = APIRouter(prefix="/internal/poster/tasks", dependencies=[Depends(authenticate)])


class Submission(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request: CreateRequest
    context: Strategy


def validate_submission(body: Submission):
    req, policy = body.request, body.context
    if (req.brief.shop_id != "market" or req.output != "cover" or req.ip_id
            or req.product_image is not None or req.product_images is not None):
        raise HTTPException(422, "商城试点仅支持 market 店铺的原图封面，不支持个人 IP")
    policy.bind(req)
    return req, policy


@internal.post("/prepare")
def prepare(body: Submission, request: Request):
    """Read only. This endpoint never schedules work or calls a model."""
    from services.catalog import query_store
    from runtime.tasks import digest
    from runtime.strategy import checksum

    req, policy = validate_submission(body)
    runner = request.app.state.runner
    items = query_store(req.brief)
    snapshot = dict(request=req.model_dump(mode="json"),
                    items=[item.model_dump(mode="json") for item in items],
                    originals=runner.agent.originals(req, items), runtime=runner.managed_config)
    return dict(snapshot=snapshot, input_digest=digest(snapshot),
                effective_digest=checksum(policy.bind(req)), skill_applied=req.use_ecom_skills is not False)


@internal.post("", status_code=202)
def submit(body: Submission, request: Request, force: bool = False,
           idempotency_key: str = Header(..., pattern=r"^[A-Za-z0-9_.:-]{1,128}$")):
    req, policy = validate_submission(body)
    request.state.library = policy.owner
    return request.app.state.runner.submit(request, req, idempotency_key, force=force, policy=policy)


def identity(x_poster_owner: str = Header(..., pattern=r"^mall:[1-9][0-9]{0,18}$")):
    return x_poster_owner


@internal.get("")
def recent(request: Request, owner: str = Depends(identity)):
    return request.app.state.runner.recent(owner, "market")


@internal.get("/{task}")
def progress(task: str, request: Request, owner: str = Depends(identity)):
    return request.app.state.runner.get(owner, task)


@internal.post("/{task}/resume", status_code=202)
def resume(task: str, request: Request, owner: str = Depends(identity)):
    # An unknown paid result always requires separate reconciliation.
    return request.app.state.runner.resume(owner, task)


@internal.get("/{task}/cover")
def cover(task: str, request: Request, owner: str = Depends(identity)):
    runner = request.app.state.runner
    record = runner.get(owner, task)
    if record["status"] != "SUCCEEDED":
        raise HTTPException(409, "封面尚未生成")
    version = runner.store.get(record["project_id"], record["result_version"], owner=owner)[2]
    if not version.image.startswith("data:"):
        return Response(status_code=204)
    mime, data = decode_image(version.image)
    return Response(data, media_type=mime)
