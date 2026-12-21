import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

import app
from workflow.delegation import LocalChatModel, delegate
from workflow.contracts import CreateRequest, Review
from workflow.engine import PosterAgent
from workflow.imaging import TraceImageTool
from runtime.store import Store
from workflow.workers import ECOM_RULES, LocalAgents, ModelAgents, visual_rules


def prompt(version):
    return next(e["prompt"] for e in version["trace"] if e.get("tool") == "image_edit")


@patch.dict("os.environ", POSTER_CATALOG="fixture")
class EcomTests(unittest.TestCase):
    def test_only_relevant_rules(self):
        promo, multi = "05-poster-banner", "shared-scene"
        for brief, expected in [
            (dict(poster_type="brand", brand_theme="轻盈", product_id="nb32"), []),
            (dict(poster_type="brand", brand_theme="轻盈", product_ids=["nb32", "h01"]), [multi]),
            (dict(poster_type="promotion", campaign_id="weekend"), [promo]),
            (dict(poster_type="promotion", campaign_ids=["weekend", "audio"]), [multi]),
        ]:
            req = CreateRequest(brief=brief)
            self.assertEqual(list(visual_rules(req.brief, True)), expected)
            self.assertFalse(visual_rules(req.brief, False))
            self.assertEqual(list(visual_rules(req.brief, req.use_ecom_skills)), [multi] if multi in expected else [])

    def test_compare_freezes_evidence_and_only_changes_visual_locally(self):
        local, images = LocalAgents(), TraceImageTool()
        agent = PosterAgent(local, images)
        with tempfile.TemporaryDirectory() as folder, \
                patch("app.services", return_value=(agent, Store(Path(folder) / "test.sqlite"))), \
                TestClient(app.app) as client, \
                patch.object(local, "run", wraps=local.run) as calls:
            req = dict(brief=dict(poster_type="promotion", campaign_ids=["weekend", "audio"]),
                       preference="面向学生")
            initial = client.post("/projects", json=req).raise_for_status().json()
            self.assertEqual([role for (role, data), _ in calls.call_args_list if data.get("ecom_visual")],
                             ["visual"])
            self.assertEqual(initial["trace"][0]["ecom_rules"], {"shared-scene": ECOM_RULES["shared-scene"]})
            with patch("workflow.engine.query_store", side_effect=AssertionError), \
                    patch("workflow.engine.query_monthly_ranking", side_effect=AssertionError):
                baseline = client.post("/projects/" + initial["id"] + "/compare").raise_for_status().json()
                result = client.post("/projects/" + baseline["id"] + "/compare").raise_for_status().json()
            self.assertEqual(result["trace"][0]["comparison_of"], baseline["id"])
            self.assertEqual([e["agent"] for e in result["trace"] if "agent" in e], ["visual"])
            self.assertEqual(client.get("/projects/" + initial["id"]).json(), initial)
            plain = client.post("/projects", json=dict(req, use_ecom_skills=False)).raise_for_status().json()
            self.assertEqual(plain["trace"][0]["ecom_rules"], {})
            self.assertEqual(prompt(plain), prompt(baseline))
            self.assertEqual(prompt(initial), prompt(result))
            self.assertEqual(baseline["spec"].pop("visual")["layout"], "free")
            self.assertEqual(result["spec"].pop("visual")["layout"], "scene")
            self.assertEqual(baseline["spec"], result["spec"])
            edit = client.post("/projects/" + result["id"] + "/edits",
                               json=dict(base_version=1, feedback="背景换深蓝")).raise_for_status().json()
            self.assertNotIn("一张有生活气息的合影", prompt(baseline))
            for v in (result, edit):
                self.assertEqual(prompt(v).count("一张有生活气息的合影"), 1)
                self.assertNotIn("面积相当", prompt(v))
                self.assertNotIn(ECOM_RULES["shared-scene"], prompt(v))
                self.assertNotIn('"specs"', prompt(v))
            self.assertEqual(edit["spec"]["visual"]["layout"], "scene")

    def test_no_hero_can_still_use_scene_and_explicit_catalog_wins(self):
        agent = PosterAgent(LocalAgents(), TraceImageTool())
        brief = dict(poster_type="promotion", campaign_ids=["weekend", "audio"])
        for preference, layout in [("两件都放在中央的书桌上", "scene"), ("做成清单", "catalog")]:
            v, _ = agent.generate(CreateRequest(brief=brief, preference=preference))
            self.assertEqual(v.spec.visual.layout, layout)
            self.assertTrue(all(item.size == "normal" for item in v.spec.visual.products.values()))

    def test_spurious_hero_is_retried_by_visual_worker(self):
        agent = PosterAgent(LocalAgents(), TraceImageTool())
        req = CreateRequest(brief=dict(poster_type="promotion", campaign_ids=["weekend", "audio"]))
        generate, seen = LocalChatModel._generate, []
        def wrong_hero(model, *args, **kwargs):
            result = generate(model, *args, **kwargs)
            if model.role == "visual":
                seen.append(model.role)
                if len(seen) == 1:
                    bad = result.generations[0].message.tool_calls[0]["args"]["concepts"][2]["design"]
                    bad["products"]["h01"]["size"] = "large"
            return result
        with patch.object(LocalChatModel, "_generate", wrong_hero):
            v, _ = agent.generate(req)
        self.assertEqual(len(seen), 2)
        self.assertEqual(v.spec.visual.products["h01"].size, "normal")

    def test_comparison_keeps_failed_review_without_redrawing(self):
        images = TraceImageTool()
        agent = PosterAgent(LocalAgents(), images)
        version, original = agent.generate(CreateRequest(brief=dict(poster_type="promotion", campaign_id="audio")))
        version.trace[0].pop("ecom_rules")
        with patch.object(images, "review", return_value=Review(status="failed", feedback="调整价签")), \
                patch.object(images, "render", wraps=images.render) as render:
            result = agent.compare("legacy", version, original)
            render.assert_called_once()
            self.assertEqual(result.review.status, "failed")
            self.assertEqual(list(result.trace[0]["ecom_rules"]), ["05-poster-banner"])

    @patch.dict("os.environ", POSTER_TEXT_BASE_URL="https://test.invalid/v1",
                POSTER_TEXT_MODEL="poster-test", POSTER_TEXT_KEY="test-only")
    def test_model_receives_rule_once_inside_skill(self):
        sent = []

        def respond(client, request, **kwargs):
            payload = json.loads(request.content)
            name, = [t["function"]["name"] for t in payload["tools"]]
            self.assertEqual(name, "VisualOptions")
            sent.append(json.loads(payload["messages"][-1]["content"]))
            args = dict(concepts=[dict(theme=t, creative_idea=t, design=dict(
                palette="蓝", composition=t, lighting="自然光", price_emphasis="large"))
                for t in ("舞台追光", "桌面静物", "海边日落")])
            call = dict(id="call-" + name, type="function", function=dict(name=name, arguments=json.dumps(args)))
            message = dict(role="assistant", content=None, tool_calls=[call])
            return httpx.Response(200, request=request, json=dict(
                id="test", model="poster-test", object="chat.completion", created=1,
                choices=[dict(index=0, message=message, finish_reason="tool_calls")]))

        with patch.object(httpx.Client, "send", autospec=True, side_effect=respond):
            agent = PosterAgent(ModelAgents(), TraceImageTool())
            rules = visual_rules(CreateRequest(brief=dict(poster_type="promotion", campaign_id="audio")).brief, True)
            delegate(agent.parent, {"visual": {"poster_type": "promotion", "ecom_visual": rules["05-poster-banner"]}})
        self.assertEqual(len(sent), 1)
        self.assertNotIn("ecom_visual", sent[0])
        self.assertEqual(sent[0]["skill"].count(rules["05-poster-banner"]), 1)
        self.assertNotIn(ECOM_RULES["shared-scene"], sent[0]["skill"])
