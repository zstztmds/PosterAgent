"""No external API requests. Verify both barriers and actual chat completion call counts."""
import json
import threading
import unittest
from unittest.mock import patch

import httpx
from pydantic import ValidationError

from workflow.contracts import ArtReview, CreateRequest
from workflow.delegation import DelegationError
from workflow.engine import PosterAgent
from workflow.imaging import TraceImageTool
from workflow.workers import LocalAgents, ModelAgents


@patch.dict("os.environ", POSTER_CATALOG="fixture")
class DirectorTests(unittest.TestCase):
    def setUp(self):
        self.req = CreateRequest(brief={"poster_type": "promotion", "campaign_id": "weekend"})
        self.images = TraceImageTool()

    @patch.dict("os.environ", POSTER_TEXT_MODEL="poster-test", POSTER_TEXT_KEY="test-only",
                POSTER_TEXT_BASE_URL="https://test.invalid/v1")
    def test_five_model_calls_and_parallel_stages(self):
        seen = []
        first = threading.Barrier(2, timeout=10)
        second = threading.Barrier(2, timeout=10)

        def respond(client, request, **kwargs):
            payload = json.loads(request.content)
            name, = [t["function"]["name"] for t in payload["tools"]]
            data = json.loads(payload["messages"][-1]["content"])
            seen.append(name)
            if name in ("ProductAnalysis", "MarketAnalysis"):
                first.wait()
                role = "product" if name == "ProductAnalysis" else "market"
                self.assertNotIn("facts", data)
                self.assertNotIn("market", data)
            elif name in ("CopyDesign", "VisualOptions"):
                self.assertEqual(set(seen[:2]), {"ProductAnalysis", "MarketAnalysis"})
                self.assertIn("32GB 内存", data["product"]["selling_points"])
                self.assertIn("audience", data["market"])
                self.assertNotIn("direction", data)
                second.wait()
                role = "copy" if name == "CopyDesign" else "visual"
            else:
                self.assertEqual(name, "ArtReview")
                self.assertEqual(len(seen), 5)
                self.assertEqual(len(data["visual"]["concepts"]), 3)
                self.assertTrue(data["copy"]["headline"])
                role = "art_review"
            args = LocalAgents().run(role, data).model_dump(mode="json", exclude_none=True)
            if role == "art_review":
                args["selected_concept"] = 2
            call = dict(id="call-" + name, type="function", function=dict(name=name, arguments=json.dumps(args)))
            message = dict(role="assistant", content=None, tool_calls=[call])
            return httpx.Response(200, request=request, json=dict(
                id="test", model="poster-test", object="chat.completion", created=1,
                choices=[dict(index=0, message=message, finish_reason="tool_calls")]))

        with patch.object(httpx.Client, "send", autospec=True, side_effect=respond):
            agent = PosterAgent(ModelAgents(), self.images)
            version, _ = agent.generate(self.req)
        self.assertEqual(len(seen), 5)
        self.assertEqual(seen[-1], "ArtReview")
        options = next(t["output"]["concepts"] for t in version.trace if t.get("agent") == "visual")
        self.assertEqual(version.spec.visual.model_dump(), options[1]["design"])
        prompts = [t["prompt"] for t in version.trace if t.get("tool") == "image_edit"]
        self.assertEqual(len(prompts), 1)
        self.assertIn(options[1]["design"]["composition"], prompts[0])
        self.assertNotIn(options[2]["design"]["composition"], prompts[0])

    def reject(self, *roles):
        return ArtReview(passed=False, reason="需要返工", issues=[
            dict(agent=r, reason="卖点偏离规格", suggestion="突出固态硬盘") for r in roles])

    def test_review_retry_is_scoped_and_ordered(self):
        agents = LocalAgents()
        agent = PosterAgent(agents, self.images)
        run = agents.run
        calls = []

        def review(role, data):
            calls.append(role)
            if role == "art_review" and calls.count(role) == 1:
                return self.reject("product", "copy")
            if data.get("review_issues"):
                self.assertEqual(data["review_issues"][0]["agent"], role)
                self.assertIn("previous_output", data)
                if role == "product":
                    return run(role, data).model_copy(update={"selling_points": ["1TB 固态硬盘"]})
                self.assertEqual(data["product"]["selling_points"], ["1TB 固态硬盘"])
            return run(role, data)

        with patch.object(agents, "run", side_effect=review):
            version, _ = agent.generate(self.req)
        self.assertEqual(calls[4:], ["art_review", "product", "copy", "art_review"])
        self.assertIn("1TB 固态硬盘", version.spec.copy_design.subheading)
        self.assertEqual(calls.count("visual"), 1)
        self.assertEqual(calls.count("market"), 1)

    def test_visual_only_exhaustion_never_renders(self):
        agent = PosterAgent(LocalAgents(), self.images)
        with patch("workflow.engine.art_review", return_value=self.reject("visual")) as review, \
                patch.object(agent.agents, "run", wraps=agent.agents.run) as calls, \
                patch.object(self.images, "render") as render:
            with self.assertRaises(DelegationError):
                agent.generate(self.req)
        self.assertEqual(review.call_count, 3)
        self.assertCountEqual([c.args[0] for c in calls.call_args_list],
                              ["market", "product", "copy", "visual", "visual", "visual"])
        render.assert_not_called()

    def test_invalid_approval(self):
        for choice in (None, 0, 4, True):
            with self.assertRaises(ValidationError):
                ArtReview(passed=True, selected_concept=choice, reason="通过",
                          direction=dict(focus="轻量", audience="学生"))
        with self.assertRaises(ValidationError):
            ArtReview(passed=False, reason="退回", issues=[])
