"""Per-task policy. Only server-defined, typed facts may enter system templates."""
import hashlib
import re
import os
from contextlib import contextmanager
from uuid import uuid4

import httpx
from contextvars import ContextVar

from pydantic import BaseModel, ConfigDict, Field, model_validator

ROLES = ("planning", "product", "market", "copy", "visual", "art_review", "patch_review", "quality")
KEYS = {*ROLES, "patch_copy", "patch_visual", "cover_skill",
        "task_product", "task_market", "task_copy", "task_visual"}
SCENES = {"holiday.cover", "promotion.cover", "launch.cover", "brand.cover", "recommendation.cover"}
COMMON = set("""ip_requirement ip_visual ip_review selling_rule edit_scope worker_rules
detail_skill shared-scene 05-poster-banner image_base image_edit
image_cover image_ip image_detail single_scene single_grid single_price
single_uniform single_feature single_showcase single_snack single_base
single_edit single_multi""".split())
TOOLS = {"ip_check", "eval_single", "eval_pair"}
VARIABLE = re.compile(r"\$\{(poster_type|product_count)\}")


def checksum(prompts):
    return hashlib.sha256("".join(f"{k}\0{prompts[k]}\0" for k in sorted(prompts)).encode()).hexdigest()


class Snapshot(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    owner: str
    common_version: int = Field(strict=True, ge=1)
    trace_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    scene: str
    strategy_version: int = Field(strict=True, ge=1)
    prompts: dict[str, str]
    digest: str

    @model_validator(mode="after")
    def validate_policy(self):
        if self.scene not in SCENES or self.prompts.keys() != KEYS | COMMON:
            raise ValueError("场景或模板清单无效")
        for text in self.prompts.values():
            if not text.strip() or len(text) > 8000 or "\0" in text or "${" in VARIABLE.sub("", text):
                raise ValueError("模板为空、超长或含未知变量")
        if checksum(self.prompts) != self.digest:
            raise ValueError("策略摘要不匹配")
        return self

    def bind(self, req):
        return self.bind_brief(req.brief, getattr(req, "use_ecom_skills", None))

    def bind_brief(self, brief, skills=None):
        if self.scene != brief.poster_type + ".cover":
            raise ValueError("活动与策略不匹配")
        variables = dict(poster_type=brief.poster_type, product_count=str(len(brief.selection)))
        return {k: VARIABLE.sub(lambda m: variables[m[1]], v) for k, v in self.prompts.items()
                if skills is not False or k not in ("cover_skill", "detail_skill", "shared-scene", "05-poster-banner")}


class Strategy(Snapshot):
    # Only the authenticated mall bridge can assign a mall owner.
    owner: str = Field(pattern=r"^mall:[1-9][0-9]{0,18}$")


class PolicyUnavailable(RuntimeError):
    pass


def _read(scene):
    secret = os.getenv("POSTER_SERVICE_TOKEN", "")
    if len(secret) < 32:
        raise PolicyUnavailable("缺少商城策略服务凭证，请检查 Java 和 Python 的 POSTER_SERVICE_TOKEN。")
    base = os.getenv("POSTER_MALL_URL", "http://127.0.0.1:8800").rstrip("/")
    try:
        response = httpx.get(base + "/internal/poster/policies/" + scene,
                             headers={"X-Poster-Token": secret}, timeout=5, trust_env=False)
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict) or data.get("scene") != scene:
            raise ValueError
        return data
    except (httpx.HTTPError, ValueError):
        raise PolicyUnavailable("无法读取已发布的海报策略，请检查商城服务、凭证和 MySQL 初始化。") from None


def tools():
    data = _read("tools")
    prompts = data.get("prompts")
    if (not isinstance(prompts, dict) or prompts.keys() != TOOLS
            or not all(isinstance(v, str) and v.strip() and "${" not in v for v in prompts.values())
            or checksum(prompts) != data.get("digest")):
        raise PolicyUnavailable("校验和评测策略异常，请检查已发布版本。")
    return prompts


def managed():
    # A credential-free, deterministic trace demo never invokes an upstream model.
    return (os.getenv("POSTER_AGENT_MODE") == "model" or os.getenv("POSTER_IMAGE_MODE") == "live"
            or bool(os.getenv("POSTER_SERVICE_TOKEN")))


def resolve(brief, owner):
    if not managed():
        return None
    scene = brief.poster_type + ".cover"
    if scene not in SCENES:
        raise PolicyUnavailable("不支持的海报场景")
    try:
        return Snapshot.model_validate(dict(_read(scene), owner=owner, trace_id=uuid4().hex))
    except ValueError:
        raise PolicyUnavailable("海报策略内容或版本异常，请检查已发布版本。") from None


@contextmanager
def session(req, owner):
    policy = resolve(req.brief, owner)
    token = current.set(policy.bind(req) if policy else None)
    try:
        yield policy
    finally:
        current.reset(token)


# LangGraph propagates context to delegated calls. Never mutate the shared graph or its role table.
current = ContextVar("poster_policy", default=None)


def prompt(key, default):
    bound = current.get()
    if bound is None:
        if managed():
            raise PolicyUnavailable("本次调用缺少已发布的提示词快照，已停止执行。")
        return default
    return bound[key]


def baseline():
    from workflow import campaign
    from workflow.workers import ROLES as instructions
    return {**{key: instructions[key][1] for key in ROLES},
            **{"task_" + k: v for k, v in campaign.TASKS.items()},
            "patch_copy": instructions["copy"][1], "patch_visual": instructions["visual"][1],
            "cover_skill": campaign.SKILLS["cover"]}


def common_baseline():
    from workflow import campaign
    from workflow.delegation import WORKER_RULES
    from workflow.workers import ECOM_RULES
    from workflow.imaging import IMAGE_RULES
    return dict(**ECOM_RULES, **IMAGE_RULES, worker_rules=WORKER_RULES,
                ip_requirement=campaign.IP_REQUIREMENT, ip_visual=campaign.IP_VISUAL,
                ip_review=campaign.IP_REVIEW, selling_rule=campaign.SELLING_RULE,
                edit_scope=campaign.EDIT_SCOPE, detail_skill=campaign.SKILLS["detail"])


def tools_baseline():
    from services import ip_vision
    from cover_eval import judge
    return dict(ip_check=ip_vision.PROMPT, eval_single=judge.PROMPT, eval_pair=judge.PAIR)
