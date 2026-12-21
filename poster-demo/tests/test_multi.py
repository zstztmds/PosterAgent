import base64
import copy
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image
from pydantic import ValidationError

from workflow.contracts import CreateRequest, EditRequest, MultiVisualPatch
from workflow.delegation import DelegationError
from workflow.engine import PosterAgent, dump
from workflow.imaging import RemoteImageTool, TraceImageTool
from runtime.store import Store
from workflow.workers import LocalAgents


def data_image(color):
    data = io.BytesIO()
    Image.new("RGB", (32, 32), color).save(data, format="PNG")
    return "data:image/png;base64," + base64.b64encode(data.getvalue()).decode("ascii")


@patch.dict(os.environ, POSTER_CATALOG="fixture", POSTER_IMAGE_PROVIDER="ark",
            POSTER_IMAGE_MODEL="mock", ARK_API_KEY="mock")
class MultiTests(unittest.TestCase):
    brief = {"poster_type": "promotion", "campaign_ids": ["audio", "weekend"]}

    def test_constraints(self):
        for ids in ([], ["audio", "audio"], list("1234567")):
            with self.assertRaises(ValidationError):
                CreateRequest(brief=dict(self.brief, campaign_ids=ids))
        with self.assertRaises(ValidationError):
            CreateRequest(brief=self.brief, product_images=["wrong length"])
        with self.assertRaises(ValidationError):
            MultiVisualPatch(products={"h01": {"price": 12}})
        with self.assertRaises(ValidationError):
            CreateRequest(brief=dict(self.brief, campaign_id="audio"))

    @patch("workflow.imaging.httpx.post")
    def test_ordered_images_storage_edit_and_quality(self, post):
        originals = [data_image("red"), data_image("green")]
        output = data_image("blue")
        post.return_value.json.return_value = {"data": [{"b64_json": output.split(",")[1]}]}
        agent = PosterAgent(LocalAgents(), RemoteImageTool(None))
        version, refs = agent.generate(CreateRequest(brief=self.brief, product_images=originals))
        first = post.call_args.kwargs["json"]
        self.assertEqual(first["image"], originals)
        cards = json.loads(first["prompt"].split("完整设计稿：")[1].split("\n本轮指令")[0])["商品列表"]
        self.assertEqual([(c["参考图序号"], c["offer_yuan"]) for c in cards], [(1, "699"), (2, "5999")])
        self.assertEqual([c["size"] for c in cards], ["normal", "normal"])
        self.assertNotIn("base64", json.dumps(version.trace))
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder)/"multi.db")
            project = store.create(refs, version)
            refs, _, saved = store.get(project)
            self.assertEqual(refs, originals)
            edit = agent.edit(saved, refs, EditRequest(base_version=1, feedback="把耳机放大，远岚移到右边"))
            self.assertEqual(post.call_args.kwargs["json"]["image"], output)
            self.assertNotIn("参考图序号", post.call_args.kwargs["json"]["prompt"])
            before = dump(saved.spec)
            expected = copy.deepcopy(before)
            expected["visual"]["products"]["h01"]["size"] = "large"
            expected["visual"]["products"]["nb32"]["position"] = "右边"
            self.assertEqual(dump(edit.spec), expected)
            store.append(project, 1, edit)
            self.assertEqual(dump(store.get(project, 1)[2].spec), before)
        vision = Mock()
        RemoteImageTool(vision).review(edit.image, refs, edit.spec, "对照", output)
        self.assertEqual(vision.run.call_args.args[2], originals + [output, edit.image])

    def test_feature_and_per_item_copy(self):
        agent = PosterAgent(LocalAgents(), TraceImageTool())
        brief = {"poster_type": "brand", "product_ids": ["h01", "nb32"], "brand_theme": "精选"}
        v, refs = agent.generate(CreateRequest(brief=brief, preference="主推耳机"))
        self.assertEqual(v.spec.visual.products["h01"].size, "large")
        self.assertEqual(v.spec.visual.products["nb32"].size, "normal")
        edited = agent.edit(v, refs, EditRequest(base_version=1, feedback="耳机卖点改成通勤好搭档"))
        self.assertEqual(edited.spec.copy_design.products["h01"].selling_point, "通勤好搭档")
        self.assertEqual(edited.spec.copy_design.products["nb32"], v.spec.copy_design.products["nb32"])
        self.assertEqual(edited.spec.visual, v.spec.visual)

    def test_reject_unknown_product_and_swapped_price(self):
        agent = PosterAgent(LocalAgents(), TraceImageTool())
        v, refs = agent.generate(CreateRequest(brief=self.brief))
        run = agent.agents.run
        def wrong(role, data):
            if role == "visual":
                return MultiVisualPatch(products={"unknown": {"size": "large"}})
            return run(role, data)
        with patch.object(agent.image_tool, "render") as render:
            with self.assertRaises(ValueError):
                agent.edit(v, refs, EditRequest(base_version=1, feedback="耳机卖点改成到手价5999元"))
            with patch.object(agent.agents, "run", side_effect=wrong), self.assertRaises(DelegationError):
                agent.edit(v, refs, EditRequest(base_version=1, feedback="耳机放大"))
            render.assert_not_called()
