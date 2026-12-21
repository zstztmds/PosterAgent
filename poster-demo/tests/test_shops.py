"""Run locally with POSTER_TEST_MYSQL=1 after seeding db/poster_shops.sql."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import app
from workflow.engine import PosterAgent
from workflow.imaging import TraceImageTool, decode_image
from runtime.store import Store
from workflow.workers import LocalAgents


class ImageProbe(TraceImageTool):
    # Exercise the same reference lookup as live mode, without an upstream API.
    mode = "live"

    def render(self, reference, spec, note):
        decode_image(reference)
        return reference


@unittest.skipUnless(os.getenv("POSTER_TEST_MYSQL") == "1", "requires local demo MySQL")
@patch.dict(os.environ, POSTER_CATALOG="mysql")
class ShopTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        agent = PosterAgent(LocalAgents(), ImageProbe())
        services = patch.object(app, "services", return_value=(agent, Store(Path(folder.name)/"test.sqlite")))
        services.start()
        self.addCleanup(services.stop)
        self.client = TestClient(app.app)

    def test_all_snack_campaigns_and_references(self):
        shop = self.client.get("/catalog?shop_id=snacks").json()
        self.assertEqual(len(shop["products"]), 5)
        self.assertEqual(set(shop["products"]), {s["product_id"] for s in shop["campaigns"].values()})
        for key, campaign in shop["campaigns"].items():
            product = shop["products"][campaign["product_id"]]
            photo = self.client.get(product["image"])
            self.assertEqual(photo.status_code, 200)
            brief = {"shop_id": "snacks", "poster_type": "promotion", "campaign_id": key}
            response = self.client.post("/projects", json={"brief": brief})
            self.assertEqual(response.status_code, 201, response.text[:200])
            v = response.json()
            facts = v["spec"]["facts"]
            self.assertEqual(facts["shop_name"], shop["shops"]["snacks"])
            self.assertEqual(facts["name"], product["name"])
            self.assertEqual(facts["offer_yuan"], campaign["price"])
            self.assertEqual(self.client.get(v["image"]).content, photo.content)
            edit = self.client.post(f"/projects/{v['id']}/edits",
                                    json={"base_version": 1, "feedback": "背景换深蓝"})
            self.assertEqual(edit.status_code, 200, edit.text[:200])
            self.assertEqual(edit.json()["spec"]["facts"], facts)

    def test_scoped_reads(self):
        digital = self.client.get("/catalog").json()
        snacks = self.client.get("/catalog?shop_id=snacks").json()
        self.assertEqual(digital["shop_id"], "digital")
        self.assertFalse(digital["products"].keys() & snacks["products"].keys())
        for source, other in [(digital, snacks), (snacks, digital)]:
            pid = next(iter(source["products"]))
            brief = {"shop_id": source["shop_id"], "product_id": pid,
                     "poster_type": "brand", "brand_theme": "周末好物"}
            self.assertEqual(self.client.post("/projects", json={"brief": brief}).status_code, 201)
            brief["shop_id"] = other["shop_id"]
            self.assertEqual(self.client.post("/projects", json={"brief": brief}).status_code, 422)
            self.assertEqual(self.client.get(f"/shops/{other['shop_id']}/products/{pid}/image").status_code, 422)
            for cid in source["campaigns"]:
                promotion = {"shop_id": other["shop_id"], "poster_type": "promotion", "campaign_id": cid}
                self.assertEqual(self.client.post("/projects", json={"brief": promotion}).status_code, 422)

    def test_five_snacks_one_query_per_category_and_scoped_edit(self):
        shop = self.client.get("/catalog?shop_id=snacks").json()
        keys = list(reversed(shop["campaigns"]))
        selected = [shop["campaigns"][k]["product_id"] for k in keys]
        brief = {"poster_type": "promotion", "shop_id": "snacks", "campaign_ids": keys}
        agent = PosterAgent(LocalAgents(), TraceImageTool())
        from workflow.contracts import CreateRequest, EditRequest
        from workflow.engine import dump
        v, refs = agent.generate(CreateRequest(brief=brief))
        self.assertEqual([p.product_id for p in v.spec.items], selected)
        self.assertEqual(sum(t.get("tool") == "query_monthly_ranking" for t in v.trace), 1)
        self.assertTrue(all(p.size == "normal" for p in v.spec.visual.products.values()))
        self.assertEqual(v.spec.visual.layout, "scene")
        self.assertNotIn("藤篮", v.spec.visual.composition)
        self.assertEqual(len(next(e["output"]["concepts"] for e in v.trace if e.get("agent") == "visual")), 3)
        prompt = next(t["prompt"] for t in v.trace if t.get("tool") == "image_edit")
        self.assertEqual(prompt.count(v.spec.items[0].period), 1)
        for item in v.spec.items:
            self.assertIn(str(item.offer_yuan), prompt)
        edit = agent.edit(v, refs, EditRequest(base_version=1, feedback="把薯片放大一点，奶糖移到右边"))
        expected = dump(v.spec)
        for p in v.spec.items:
            if "薯片" in p.name:
                expected["visual"]["products"][p.product_id]["size"] = "large"
            if "奶糖" in p.name:
                expected["visual"]["products"][p.product_id]["position"] = "右边"
        self.assertEqual(dump(edit.spec), expected)
        other = next(iter(self.client.get("/catalog").json()["products"]))
        mixed = {"poster_type": "holiday", "shop_id": "snacks", "holiday": "元旦",
                 "product_ids": [selected[0], other]}
        self.assertEqual(self.client.post("/projects", json={"brief": mixed}).status_code, 422)
