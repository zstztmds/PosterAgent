import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import httpx

from workflow import delegation
from workflow.contracts import CreateRequest, EditRequest
from workflow.delegation import LocalChatModel, create_supervisor, delegate
from workflow.engine import PosterAgent
from workflow.imaging import TraceImageTool
from workflow.workers import LocalAgents, ModelAgents


class DelegationTests(unittest.TestCase):
    @patch.dict("os.environ", POSTER_CATALOG="fixture")
    def test_single_parent_concurrent_projects_and_edits(self):
        with patch.object(delegation, "create_deep_agent", wraps=delegation.create_deep_agent) as build:
            agent = PosterAgent(LocalAgents(), TraceImageTool())

            def generate(campaign):
                req = CreateRequest(brief={"poster_type": "promotion", "campaign_id": campaign})
                version, original = agent.generate(req)
                return agent.edit(version, original, EditRequest(base_version=1, feedback="背景换深蓝"))

            with ThreadPoolExecutor(max_workers=2) as pool:
                laptop, headphones = pool.map(generate, ["weekend", "audio"])
            build.assert_called_once()
            children = build.call_args.kwargs["subagents"]
            self.assertEqual({c["name"] for c in children}, {"product", "market", "copy", "visual"})
            self.assertTrue(all("response_format" in c and "runnable" not in c for c in children))
            for version, name, point in [(laptop, "远岚", "32GB 内存"), (headphones, "岸声", "主动降噪")]:
                self.assertIn(name, version.spec.copy_design.headline)
                self.assertIn(point, version.spec.product.selling_points)
                self.assertEqual([e["agent"] for e in version.trace if "agent" in e], ["copy", "visual"])

    @patch.dict("os.environ", POSTER_TEXT_BASE_URL="https://test.invalid/v1",
                POSTER_TEXT_MODEL="poster-test", POSTER_TEXT_KEY="test-only")
    def test_openai_tool_strategy_sends_missing_field_back_to_child(self):
        # Exercise ChatOpenAI serialization and the real subagent loop without network calls.
        requests = []

        def respond(client, request, **kwargs):
            payload = json.loads(request.content)
            requests.append(payload)
            names = [t["function"]["name"] for t in payload["tools"]]
            self.assertEqual(names, ["CopyDesign"])
            args = {"headline": "周末焕新", "subheading": "轻松办公"}
            if len(requests) == 2:
                args["cta"] = "查看活动"
            call = {"id": f"call-{len(requests)}", "type": "function",
                    "function": {"name": names[0], "arguments": json.dumps(args)}}
            message = {"role": "assistant", "content": None, "tool_calls": [call]}
            return httpx.Response(200, request=request, json={
                "id": "chatcmpl-test", "model": "poster-test", "object": "chat.completion", "created": 1,
                "choices": [{"index": 0, "message": message, "finish_reason": "tool_calls"}]})

        with patch.object(httpx.Client, "send", autospec=True, side_effect=respond):
            parent = create_supervisor(ModelAgents())
            result = delegate(parent, {"copy": {"poster_type": "promotion", "facts": {"price": "5999"}}})
        self.assertEqual(result["copy"].cta, "查看活动")
        self.assertEqual(len(requests), 2)
        self.assertTrue(all("thinking" not in r for r in requests))
        self.assertIn("5999", requests[0]["messages"][-1]["content"])
        feedback = requests[1]["messages"][-1]
        self.assertEqual(feedback["role"], "tool")
        self.assertIn("cta", feedback["content"])

    @patch.dict("os.environ", POSTER_CATALOG="fixture")
    @patch.dict("os.environ", POSTER_TEXT_BASE_URL="https://api.deepseek.com",
                POSTER_TEXT_MODEL="deepseek-flash", POSTER_TEXT_KEY="test-only")
    def test_model_patch_tools_and_parent_judge(self):
        req = CreateRequest(brief={"poster_type": "promotion", "campaign_id": "weekend"})
        first, original = PosterAgent(LocalAgents(), TraceImageTool()).generate(req)
        audits, tools_seen = [], []

        def respond(client, request, **kwargs):
            payload = json.loads(request.content)
            self.assertEqual(payload["thinking"], {"type": "disabled"})
            data = json.loads(payload["messages"][-1]["content"])
            message = {"role": "assistant", "content": None}
            if "tools" not in payload:
                audits.append(data)
                issues = [] if len(audits) == 2 else [
                    {"agent": "copy", "field": "cta", "reason": "按钮文案不应改变"}]
                message["content"] = json.dumps({"passed": not issues, "issues": issues})
            else:
                name, = [t["function"]["name"] for t in payload["tools"]]
                tools_seen.append(name)
                if name == "CopyPatch":
                    args = [{} if data.get("review_issues") else {"cta": "误改"}]
                elif name == "VisualPatch":
                    args = [{"palette": "深蓝"}]
                else:
                    self.fail(f"修图时不应使用 {name}")
                message["tool_calls"] = [
                    {"id": f"call-{i}", "type": "function",
                     "function": {"name": name, "arguments": json.dumps(a)}} for i, a in enumerate(args)]
            return httpx.Response(200, request=request, json={
                "id": "chatcmpl-test", "model": "poster-test", "object": "chat.completion", "created": 1,
                "choices": [{"index": 0, "message": message,
                             "finish_reason": "tool_calls" if "tools" in payload else "stop"}]})

        with patch.object(httpx.Client, "send", autospec=True, side_effect=respond):
            agent = PosterAgent(ModelAgents(), TraceImageTool())
            edit = agent.edit(first, original, EditRequest(base_version=1, feedback="背景换深蓝"))
        self.assertCountEqual(tools_seen, ["CopyPatch", "VisualPatch", "CopyPatch"])
        self.assertEqual(edit.trace[0]["text_model"], "deepseek-flash")
        self.assertEqual(len(audits), 2)
        self.assertEqual(audits[0]["copy"], first.spec.copy_design.model_dump())
        self.assertEqual(audits[0]["feedback"], "背景换深蓝")
        self.assertEqual(audits[1]["patches"], {"visual": {"palette": "深蓝"}, "copy": {}})
        self.assertEqual(edit.spec.copy_design, first.spec.copy_design)
        self.assertEqual(edit.spec.visual.palette, "深蓝")

    @patch.dict("os.environ", POSTER_CATALOG="fixture")
    def test_plain_text_response_retries_only_that_worker(self):
        agent = PosterAgent(LocalAgents(), TraceImageTool())
        generate = LocalChatModel._generate
        attempts = []

        def plain_text(model, *args, **kwargs):
            response = generate(model, *args, **kwargs)
            attempts.append(model.role)
            if model.role == "visual" and attempts.count("visual") == 1:
                message = response.generations[0].message
                message.content = "建议使用暖色"
                message.tool_calls = []
            return response

        req = CreateRequest(brief={"poster_type": "promotion", "campaign_id": "audio"})
        with patch.object(LocalChatModel, "_generate", plain_text):
            agent.generate(req)
        self.assertEqual(attempts.count("visual"), 2)
        for role in ("product", "market", "copy"):
            self.assertEqual(attempts.count(role), 1)

    @patch.dict("os.environ", POSTER_CATALOG="fixture")
    def test_invalid_worker_stops_before_image_generation(self):
        agent = PosterAgent(LocalAgents(), TraceImageTool())
        generate = LocalChatModel._generate
        attempts = []

        def broken(model, *args, **kwargs):
            response = generate(model, *args, **kwargs)
            if model.role == "copy":
                attempts.append(model.role)
                del response.generations[0].message.tool_calls[0]["args"]["cta"]
            return response

        req = CreateRequest(brief={"poster_type": "promotion", "campaign_id": "weekend"})
        with patch.object(LocalChatModel, "_generate", broken), patch.object(agent.image_tool, "render") as render:
            with self.assertRaises(delegation.DelegationError):
                agent.generate(req)
            self.assertEqual(len(attempts), 3)
            render.assert_not_called()
