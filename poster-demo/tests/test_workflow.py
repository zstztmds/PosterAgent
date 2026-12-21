import base64
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

import app
from workflow.contracts import CreateRequest, EditRequest, Review, VisualPatch
from workflow.engine import PosterAgent
from workflow.imaging import ImageServiceError, RemoteImageTool, TraceImageTool
from runtime.store import Store
from workflow.workers import LocalAgents


class ReviewSequence(TraceImageTool):
    def __init__(self, failures):
        self.failures = failures

    def review(self, *args):
        self.failures -= 1
        return Review(status="failed", feedback="价格文字与设计稿不一致，请按原数值重绘") if self.failures >= 0 else Review(status="passed")


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        catalog_mode = patch.dict("os.environ", POSTER_CATALOG="fixture")
        catalog_mode.start()
        self.addCleanup(catalog_mode.stop)
        self.agent = PosterAgent(LocalAgents(), TraceImageTool())
        self.folder = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.folder.name) / "state.sqlite")
        self.services = patch.object(app, "services", return_value=(self.agent, self.store))
        self.services.start()
        self.addCleanup(self.services.stop)
        self.addCleanup(self.folder.cleanup)
        self.client = TestClient(app.app)
        self.input = {"brief": {"poster_type": "promotion", "campaign_id": "weekend"}}

    @patch.dict("os.environ", POSTER_AGENT_MODE="model", POSTER_IMAGE_MODE="live", POSTER_VISION_REVIEW="0",
                POSTER_TEXT_KEY="test-only", POSTER_TEXT_MODEL="deepseek-flash",
                POSTER_IMAGE_PROVIDER="ark", POSTER_IMAGE_MODEL="test-image", ARK_API_KEY="test-only")
    def test_text_only_deepseek_and_live_image_configuration(self):
        mode = self.client.get("/mode").json()
        self.assertEqual(mode["text_model"], "deepseek-flash")
        self.assertNotIn("test-only", str(mode))
        self.assertFalse(mode["vision_review"])
        with patch("app.Store", return_value=self.store), patch("app.PosterAgent") as build:
            app._services.__wrapped__()
            self.assertIsNone(build.call_args.args[1].vision)

    def test_upstream_error_labels_stage_without_exposing_model_payload(self):
        import httpx
        from openai import BadRequestError
        response = httpx.Response(400,request=httpx.Request("POST","https://api.deepseek.com/chat/completions"))
        error = BadRequestError("missing tool_call_id: private-prompt", response=response, body=None)
        run = self.agent.agents.run

        def fail_visual(role, context):
            if role == "visual":
                raise error
            return run(role, context)

        with patch.object(self.agent.agents, "run", side_effect=fail_visual), self.assertLogs("app") as logs:
            r = self.client.post("/projects", json=self.input)
        self.assertEqual(r.status_code, 502)
        for text in (r.json()["detail"], logs.output[0]):
            for expected in ("DeepSeek", "视觉设计", "HTTP 400", "回执"):
                self.assertIn(expected, text)
            self.assertNotIn("private-prompt", text)

    def test_versioned_route_and_slot_isolation(self):
        first = self.client.post("/projects", json=self.input)
        self.assertEqual(first.status_code, 201, first.text)
        v1 = first.json()
        self.assertEqual([e["agent"] for e in v1["trace"] if "agent" in e], ["product","market","copy","visual"])
        self.assertEqual(v1["spec"]["facts"]["offer_yuan"], "5999")
        endpoint = f"/projects/{v1['id']}"
        edit = {"base_version": 1, "feedback": "价格放大，背景换深蓝"}
        response = self.client.post(endpoint + "/edits", json=edit)
        self.assertEqual(response.status_code, 200, response.text)
        v2 = response.json()
        self.assertEqual([e["agent"] for e in v2["trace"] if "agent" in e], ["copy", "visual"])
        self.assertEqual([e["output"] for e in v2["trace"] if e.get("agent") == "copy"], [{}])
        self.assertEqual(v2["spec"]["visual"]["palette"], "深蓝")
        self.assertEqual(v2["spec"]["visual"]["price_emphasis"], "large")
        self.assertEqual(v1["spec"]["copy"], v2["spec"]["copy"])
        self.assertEqual(next(e["reference"] for e in v2["trace"] if "reference" in e), v1["image"])
        self.assertEqual(self.client.post(endpoint+"/edits", json=edit).status_code, 409)
        self.assertEqual(self.client.get(endpoint+"/versions/1").json()["spec"], v1["spec"])
        v3 = self.client.post(endpoint+"/edits",json={"base_version":2,"feedback":"标题改成：周末焕新"}).json()
        self.assertEqual(v3["spec"]["copy"]["headline"],"周末焕新")
        self.assertEqual(v3["spec"]["visual"],v2["spec"]["visual"])
        self.assertEqual(self.client.post(endpoint+"/edits",json={"base_version":3,"feedback":"价格改为 4999"}).status_code,422)
        self.assertEqual(self.client.get(endpoint).json()["version"], 3)

    def test_reflection_uses_parent_and_stops(self):
        req = CreateRequest.model_validate(self.input)
        for failures, count, status in [(1, 2, "passed"), (9, 3, "failed")]:
            with self.subTest(failures=failures):
                v, _ = PosterAgent(LocalAgents(), ReviewSequence(failures)).generate(req)
                calls = [e for e in v.trace if e.get("tool") == "image_edit"]
                self.assertEqual(len(calls), count)
                self.assertTrue(calls[1]["reference"].startswith("mock://"))
                self.assertEqual(v.review.status, status)
                self.assertTrue(any(e.get("source") == "reflection" for e in v.trace))
                self.assertTrue(any(e.get("parent") == "merge" and e["render_only"] for e in v.trace))
                self.assertEqual(sum(e.get("parent") == "patch_review" for e in v.trace), count-1)

    def test_separate_title_slots(self):
        v1 = self.client.post("/projects", json=dict(self.input, preference="副标题改成轻松办公")).json()
        self.assertEqual(v1["spec"]["copy"]["subheading"], "轻松办公")
        self.assertIn("远岚", v1["spec"]["copy"]["headline"])
        v2 = self.client.post(f"/projects/{v1['id']}/edits", json={
            "base_version": 1, "feedback": "主标题改成春季焕新，副标题改成随时出发"}).json()
        self.assertEqual(v2["spec"]["copy"], dict(v1["spec"]["copy"], headline="春季焕新", subheading="随时出发"))
        self.assertEqual(v1["spec"]["visual"], v2["spec"]["visual"])

    def test_layout_feedback_changes_only_composition(self):
        v1 = self.client.post("/projects", json=self.input).json()
        note = "不要把文字放到电脑桌面"
        response = self.client.post(f"/projects/{v1['id']}/edits", json={"base_version": 1, "feedback": note})
        self.assertEqual(response.status_code, 200, response.text)
        v2 = response.json()
        expected = v1["spec"]
        expected["visual"]["composition"] += "，" + note
        self.assertEqual(v2["spec"], expected)
        trace = v2["trace"]
        self.assertEqual([e.get("parent") or e.get("agent") or e.get("tool") or "quality" for e in trace],
                         ["revision", "copy", "visual", "patch_review", "merge", "image_edit", "quality"])
        self.assertEqual(trace[1]["output"], {})
        self.assertEqual(list(trace[2]["output"]), ["composition"])
        self.assertIn(note, trace[5]["prompt"])
        self.assertEqual(trace[5]["reference"], v1["image"])

    def test_rejected_patch_is_replaced_only_for_its_worker(self):
        v1 = self.client.post("/projects", json=self.input).json()
        run = self.agent.agents.run
        seen = []

        def inject_error(role, data):
            seen.append((role, data))
            if role == "visual" and "review_issues" not in data:
                return VisualPatch(lighting="意外改动")
            return run(role, data)

        with patch.object(self.agent.agents, "run", side_effect=inject_error):
            result = self.client.post(f"/projects/{v1['id']}/edits", json={
                "base_version": 1, "feedback": "标题改成周末焕新，背景换深蓝"})
        self.assertEqual(result.status_code, 200, result.text)
        v2 = result.json()
        self.assertEqual(v2["spec"]["visual"], dict(v1["spec"]["visual"], palette="深蓝"))
        self.assertEqual(v2["spec"]["copy"]["headline"], "周末焕新")
        self.assertEqual([role for role, _ in seen].count("copy"), 1)
        self.assertEqual([role for role, _ in seen].count("patch_review"), 2)
        first, retry = [data for role, data in seen if role == "visual"]
        self.assertEqual(retry["visual"], first["visual"])
        self.assertEqual({i["field"] for i in retry["review_issues"]}, {"palette", "lighting"})
        self.assertEqual(retry["previous_patches"]["copy"], {"headline": "周末焕新"})
        self.assertEqual([e["output"]["passed"] for e in v2["trace"] if e.get("parent") == "patch_review"],
                         [False, True])

    def test_review_exhaustion_does_not_render_or_commit(self):
        v1 = self.client.post("/projects", json=self.input).json()
        endpoint = f"/projects/{v1['id']}"
        run = self.agent.agents.run

        def always_wrong(role, data):
            return VisualPatch(palette="黑金") if role == "visual" else run(role, data)

        with patch.object(self.agent.agents, "run", side_effect=always_wrong) as calls, \
             patch.object(self.agent.image_tool, "render") as render:
            result = self.client.post(endpoint+"/edits", json={"base_version": 1, "feedback": "背景换深蓝"})
            self.assertEqual(result.status_code, 502, result.text)
            self.assertIn("visual.palette", result.json()["detail"])
            self.assertEqual(sum(c.args[0] == "visual" for c in calls.call_args_list), 3)
            self.assertEqual(sum(c.args[0] == "copy" for c in calls.call_args_list), 1)
            render.assert_not_called()
        self.assertEqual(self.client.get(endpoint).json(), v1)

    def test_price_claim_checked_before_render_or_save(self):
        render = self.agent.image_tool.render
        with patch.object(self.agent.image_tool, "render", wraps=render) as spy:
            for amount in ("到手价4999元", "￥4,999", "活动价：４９９９"):
                response = self.client.post("/projects", json=dict(self.input, preference="标题改成" + amount))
                self.assertEqual(response.status_code, 422, response.text)
            spy.assert_not_called()
            first = self.client.post("/projects", json=dict(self.input, preference="标题改成到手价5999元")).json()
            endpoint = f"/projects/{first['id']}"
            rejected = self.client.post(endpoint + "/edits", json={"base_version": 1, "feedback": "副标题改成仅售4999元"})
            self.assertEqual(rejected.status_code, 422)
            self.assertEqual(self.client.get(endpoint).json()["version"], 1)
            self.assertEqual(spy.call_count, 1)

    def test_edit_reflection_retains_objective_and_comparison_images(self):
        first, original = self.agent.generate(CreateRequest.model_validate(self.input))
        tool = Mock(mode="trace")
        tool.render.side_effect = ["mock://a", "mock://b", "mock://c"]
        tool.review.side_effect = [Review(status="failed", feedback=note) for note in
                                   ("按设计稿重绘商品型号", "按设计稿重绘商品价格")] + [Review(status="passed")]
        request = EditRequest(base_version=1, feedback="背景换深蓝")
        version = PosterAgent(LocalAgents(), tool).edit(first, original, request)
        self.assertEqual(version.review.status, "passed")
        self.assertEqual([c.args[0] for c in tool.render.call_args_list], [first.image, "mock://a", "mock://b"])
        for render_call, review_call in zip(tool.render.call_args_list, tool.review.call_args_list):
            self.assertEqual(render_call.args[2], review_call.args[3])
            self.assertIn(request.feedback, review_call.args[3])
            self.assertEqual(review_call.args[4], first.image)
        for term in ("商品型号", "商品价格"):
            self.assertIn(term, tool.review.call_args.args[3])
        with patch.dict("os.environ", POSTER_IMAGE_PROVIDER="openai", POSTER_IMAGE_MODEL="test", POSTER_IMAGE_KEY="test"):
            vision = Mock()
            remote = RemoteImageTool(vision)
            remote.review(version.image, original, version.spec, request.feedback, first.image)
            self.assertEqual(vision.run.call_args.args[2], [original, first.image, version.image])
            remote.review(first.image, original, first.spec, "首版生成", original)
            self.assertEqual(vision.run.call_args.args[2], [original, first.image])

    @patch.dict("os.environ", POSTER_IMAGE_PROVIDER="ark", POSTER_IMAGE_MODEL="doubao-seedream-5-5-261028",
                ARK_API_KEY="test-key")
    @patch("workflow.imaging.httpx.post")
    def test_ark_render_and_revision(self, post):
        from io import BytesIO
        from PIL import Image
        buffer = BytesIO()
        Image.new("RGB", (32, 32)).save(buffer, format="PNG")
        encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
        source = BytesIO()
        Image.new("RGB", (32, 32), "white").save(source, format="PNG")
        original = "data:image/png;base64," + base64.b64encode(source.getvalue()).decode("ascii")
        post.return_value.json.return_value = {"data": [{"b64_json": encoded}]}
        self.agent.image_tool = RemoteImageTool(None)
        first = self.client.post("/projects", json=dict(self.input, product_image=original))
        self.assertEqual(first.status_code, 201, first.text)
        self.assertEqual(first.json()["review"]["status"], "unverified")
        self.assertNotIn("test-key", first.text)
        self.assertNotIn(encoded, first.text)
        self.assertEqual(post.call_args.args[0], "https://ark.cn-beijing.volces.com/api/v3/images/generations")
        self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], "Bearer test-key")
        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["image"], original)
        self.assertEqual(payload["response_format"], "b64_json")
        self.assertEqual(payload["background"], "opaque")
        self.assertEqual(self.client.get(first.json()["image"]).content, buffer.getvalue())
        endpoint = f"/projects/{first.json()['id']}/edits"
        edit = self.client.post(endpoint, json={"base_version": 1, "feedback": "背景换深蓝"})
        self.assertEqual(edit.status_code, 200, edit.text)
        self.assertEqual(post.call_args.kwargs["json"]["image"], "data:image/png;base64," + encoded)
        self.assertIn("背景换深蓝", post.call_args.kwargs["json"]["prompt"])
        self.assertEqual(post.call_count, 2)
        post.return_value.json.return_value = {"data": []}
        with self.assertRaises(ImageServiceError):
            self.agent.image_tool.render(original, self.store.get(first.json()["id"])[2].spec, "重绘")

    def test_ark_model_usage_limit(self):
        import httpx
        from workflow.imaging import image_failure
        response = httpx.Response(429, json={"error": {"code": "SetLimitExceeded", "message": "account-private"}})
        message = str(image_failure(response))
        self.assertIn("SetLimitExceeded", message)
        self.assertIn("开通管理", message)
        self.assertNotIn("account-private", message)
        self.assertNotIn("开通管理", str(image_failure(httpx.Response(429, text="busy"))))

    def test_required_type_fields_and_tool_errors(self):
        for kind in ("promotion","launch","brand","holiday"):
            response = self.client.post("/projects", json={"brief":{"poster_type":kind}})
            self.assertEqual(response.status_code, 422)
        self.assertEqual(self.client.post("/projects",json={"brief":{"poster_type":"holiday","product_id":"missing","holiday":"春节"}}).status_code,422)
        self.assertEqual(set(self.client.get("/schemas").json()["workers"]), {"product","market","copy","visual"})
        self.assertIn("海报 Agent", self.client.get("/").text)
