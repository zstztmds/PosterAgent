"""One reusable Deep Agent. All mutable poster data belongs to a single invocation."""
import json
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from uuid import uuid4

import httpx
from openai import APIError
from deepagents import create_deep_agent
from deepagents.middleware.subagents import SUBAGENT_RESPONSE_FORMAT_CONFIG_KEY
from deepagents.profiles import GeneralPurposeSubagentProfile, HarnessProfile, register_harness_profile
from langchain.agents.middleware import after_model, wrap_model_call, wrap_tool_call
from langchain.agents.structured_output import ToolStrategy
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage, SystemMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import ValidationError

from workflow.contracts import ArtReview, MULTI_OUTPUTS, MULTI_PATCHES, PATCHES, CAMPAIGN_OUTPUTS, CampaignPlan
from runtime import strategy
from workflow.workers import LocalAgents, ModelAgents, ROLES, scene_schema, skill_text

WORKERS = ("product", "market", "copy", "visual")
MAX_ATTEMPTS = 3


class DelegationError(RuntimeError):
    """Safe to display without including private prompts or model responses."""


@contextmanager
def model_stage(stage):
    try:
        yield
    except (APIError, httpx.HTTPError) as exc:
        # Attach only a fixed stage label, never the task payload or prompt.
        exc.poster_stage = stage
        raise


@dataclass
class Batch:
    inputs: dict
    patch: bool = False
    review: bool = False
    planning: bool = False
    results: dict = field(default_factory=dict)
    on_result: object = None

    def schema(self, role):
        if not self.patch and self.inputs[role].get("campaign"):
            return CAMPAIGN_OUTPUTS[role]
        if role == "visual" and not self.patch and self.inputs[role].get("product_ids") and self.inputs[role].get("ecom_visual"):
            return scene_schema(self.inputs[role].get("preference", ""))
        if self.inputs[role].get("product_ids") and role in MULTI_OUTPUTS:
            return (MULTI_PATCHES if self.patch else MULTI_OUTPUTS)[role]
        return PATCHES[role] if self.patch else ROLES[role][0]


def tool_call(name, args):
    return {"name": name, "args": args, "id": uuid4().hex, "type": "tool_call"}


class LocalChatModel(BaseChatModel):
    """Offline model adapter. The SDK still runs task, ToolStrategy and retries."""
    role: str
    rules: LocalAgents
    model_name: str = "poster:local"

    @property
    def _llm_type(self):
        return "poster-local"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        data = json.loads(next(m.content for m in messages if isinstance(m, HumanMessage)))
        role = "planning" if self.role == "art_review" and data.get("task") == "planning" else self.role
        result = self.rules.run(role, data)
        calls = [tool_call(type(result).__name__, result.model_dump(mode="json", exclude_none=True))]
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content="", tool_calls=calls))])


WORKER_RULES = (" 按 skill 执行。mode=full 时用工具提交完整结果。"
                "mode=patch 时仅提交 feedback 要求修改的字段，无需改动时也必须调用工具提交 {}。"
                "若输出包含 products，以 product_ids 中的商品 ID 为键，不使用场次 ID。全量覆盖每个 ID，增量仅提交涉及的商品与字段。"
                "campaign 为真时按图集任务说明执行，封面不强制出现任何商品、价签和卖点清单。"
                "商品名称和价格由系统提供，不得写入卖点或统一文案。每款卖点只写一个短语。默认 size=normal，只有明确要求才分主次。"
                "保留旧字段中未涉及的约束，排版变化不改文案，成图错误不改正确的设计稿。"
                "若收到 review_issues，全量模式参考 previous_output 和修改意见重新提交本角色完整成果，保留未被要求改动的部分。"
                "增量模式参考 previous_patches 和审核理由，重新提交本角色相对原稿的全部必要增量。")


@wrap_model_call
def worker_policy(request, handler):
    # Count only this child's model turns, including malformed structured responses.
    if sum(isinstance(m, AIMessage) for m in request.messages) >= MAX_ATTEMPTS:
        raise DelegationError(f"子 Agent 连续 {MAX_ATTEMPTS} 次未能输出符合格式的结果。")
    # ToolStrategy adds its own output tool and handles field-level errors.
    if strategy.current.get() is not None:
        # dispatch builds the assignment itself. The merchant's input remains JSON in a human message.
        payload = json.loads(next(m.content for m in request.messages if isinstance(m, HumanMessage)))
        return handler(request.override(tools=[], system_message=SystemMessage(
            content=payload["assignment"] + strategy.prompt("worker_rules", WORKER_RULES))))
    return handler(request.override(tools=[]))


@after_model(can_jump_to=["model"])
def require_output(state, runtime):
    # Some compatible endpoints ignore tool_choice and return plain text.
    last = state["messages"][-1]
    if isinstance(last, AIMessage) and not last.tool_calls and "structured_response" not in state:
        # ChatOpenAI serializes invalid_tool_calls back into assistant.tool_calls.
        # ToolStrategy cannot parse those calls and therefore never acknowledges them.
        if last.invalid_tool_calls:
            if any(not call.get("id") for call in last.invalid_tool_calls):
                raise DelegationError("子 Agent 返回的工具调用缺少 ID，无法安全重试。")
            return {"jump_to": "model", "messages": [
                ToolMessage(tool_call_id=call["id"], status="error",
                            content="工具参数不是有效的 JSON。请检查引号和括号，重新调用指定工具提交完整合法的 JSON。")
                for call in last.invalid_tool_calls]}
        return {"jump_to": "model", "messages": [
            HumanMessage(content="上次未调用结构化输出工具，请调用本轮指定的工具提交结果。")]}


@wrap_tool_call
def task_format(request, handler):
    """Override only this task's schema, never the shared graph or sibling tasks."""
    runtime = request.runtime
    if request.tool_call["name"] != "task":
        return handler(request)
    role = request.tool_call["args"]["subagent_type"]
    batch = runtime.context
    schema = batch.schema(role)
    if schema is not ROLES[role][0]:
        config = runtime.config
        options = {**config.get("configurable", {}),
                   SUBAGENT_RESPONSE_FORMAT_CONFIG_KEY: ToolStrategy(schema, handle_errors=True)}
        scoped = replace(runtime, config={**config, "configurable": options})
        request = replace(request, runtime=scoped)
    with model_stage({"product":"商品分析","market":"市场分析","copy":"文案设计","visual":"视觉设计"}[role]):
        result = handler(request)
    # Commit each validated sibling before waiting for the rest of the batch.
    update = getattr(result, "update", None)
    messages = update.get("messages", []) if isinstance(update, dict) else [result]
    for msg in messages:
        if not batch.on_result or not isinstance(msg, ToolMessage) or msg.status != "success":
            continue
        if msg.tool_call_id != request.tool_call["id"]:
            continue
        try:
            value = schema.model_validate_json(msg.content)
        except (ValidationError, TypeError):
            pass  # dispatch reports the same contract error as the synchronous path
        else:
            batch.on_result(role, value)
            break
    return result


@wrap_model_call
def dispatch(request, handler):
    """Deterministic task batches, model decisions for planning and art review."""
    batch = request.runtime.context
    if batch.review or batch.planning:
        if sum(isinstance(m, AIMessage) for m in request.messages) >= MAX_ATTEMPTS:
            raise DelegationError("父 Agent 连续返回无效结果，已停止生图。")
        schema = CampaignPlan if batch.planning else ArtReview
        key = "planning" if batch.planning else "art_review"
        prompt = strategy.prompt(key, ROLES[key][1])
        with model_stage("需求分发" if batch.planning else "艺术总监审核"):
            return handler(request.override(tools=[], system_message=SystemMessage(content=prompt),
                model_settings={**request.model_settings,"poster_schema":schema.__name__},
                response_format=ToolStrategy(schema, handle_errors=True)))
    by_id = {call["id"]: call["args"]["subagent_type"]
             for msg in request.messages if isinstance(msg, AIMessage) for call in msg.tool_calls}
    for msg in request.messages:
        if isinstance(msg, ToolMessage) and msg.tool_call_id in by_id:
            role = by_id[msg.tool_call_id]
            try:
                batch.results[role] = batch.schema(role).model_validate_json(msg.content)
            except (ValidationError, TypeError) as exc:
                raise DelegationError(f"{role} 子 Agent 没有返回有效的结构化结果。") from exc
    if by_id:
        if batch.results.keys() != batch.inputs.keys():
            raise DelegationError("本阶段子任务未全部完成")
        return AIMessage(content="本阶段委派完成")
    calls = []
    for role, context in batch.inputs.items():
        key = "patch_" + role if batch.patch else role
        data = dict(context, assignment=strategy.prompt(key, ROLES[role][1]), mode="patch" if batch.patch else "full")
        data["skill"] = skill_text(data["poster_type"], role)
        if data.get("ecom_visual") and not isinstance(request.model, LocalChatModel):
            data["skill"] += "\n" + data.pop("ecom_visual")
        args = {"subagent_type": role, "description": json.dumps(data, ensure_ascii=False)}
        calls.append(tool_call("task", args))
    return AIMessage(content="", tool_calls=calls)


def create_supervisor(agents):
    if isinstance(agents, ModelAgents):
        from langchain_openai import ChatOpenAI
        class PosterChat(ChatOpenAI):
            def bind_tools(self,tools,*,poster_schema=None,**kwargs):
                # LangChain binds the full registered union even under a narrower ToolStrategy.
                if poster_schema:
                    tools = [tool for tool in tools if getattr(tool,"name",None)==poster_schema]
                    if len(tools)!=1:
                        raise DelegationError("父 Agent 输出工具不可用")
                return super().bind_tools(tools,**kwargs)

        model = PosterChat(model=agents.model, api_key=agents.key, base_url=agents.url,
                           extra_body=agents.extra_body or None, timeout=120, max_retries=1)
        profile_key = f"openai:{agents.model}" if ":" not in agents.model else None
    else:
        model = LocalChatModel(role="art_review", rules=agents)
        profile_key = model.model_name
    # Disable the SDK's extra general-purpose worker for models with a valid profile key.
    # The invocation allowlist is enforced independently, including for custom model IDs.
    if profile_key:
        register_harness_profile(profile_key, HarnessProfile(
            general_purpose_subagent=GeneralPurposeSubagentProfile(enabled=False)))
    subagents = []
    for role in WORKERS:
        schema, task = ROLES[role]
        subagents.append({
            "name": role, "description": task,
            "system_prompt": task + WORKER_RULES,
            "model": model if isinstance(agents, ModelAgents) else LocalChatModel(role=role, rules=agents),
            "response_format": ToolStrategy(schema, handle_errors=True),
            "middleware": [worker_policy, require_output],
        })
    return create_deep_agent(
        model=model, name="poster_supervisor", context_schema=Batch,
        system_prompt=ROLES["art_review"][1], response_format=ToolStrategy(ArtReview | CampaignPlan, handle_errors=True),
        middleware=[dispatch, task_format], subagents=subagents)


def delegate(parent, inputs, *, patch=False, on_result=None):
    if not inputs:
        return {}
    if not set(inputs).issubset(PATCHES if patch else WORKERS):
        raise DelegationError("任务包含未授权的角色")
    batch = Batch(inputs, patch=patch, on_result=on_result)
    parent.invoke({"messages": [HumanMessage(content="执行本批任务")]},
                  context=batch, config={"recursion_limit": 24})
    if batch.results.keys() != inputs.keys():
        raise DelegationError("父 Agent 未完成全部委派。")
    return batch.results


def plan_campaign(parent, data):
    result = parent.invoke({"messages": [HumanMessage(content=json.dumps(dict(data,task="planning"), ensure_ascii=False))]},
                           context=Batch({}, planning=True), config={"recursion_limit": 24})
    plan = result.get("structured_response")
    if not isinstance(plan, CampaignPlan):
        raise DelegationError("父 Agent 未返回有效的分发计划")
    return plan


def art_review(parent, data):
    result = parent.invoke({"messages": [HumanMessage(content=json.dumps(data, ensure_ascii=False))]},
                           context=Batch({}, review=True), config={"recursion_limit": 24})
    review = result.get("structured_response")
    if not isinstance(review, ArtReview):
        raise DelegationError("艺术总监未返回有效的决策，已停止生图。")
    return review
