"""Real graph, mocked catalogue and image transport. No external model calls."""
import base64
import json
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient
from langchain_core.messages import HumanMessage, SystemMessage

import app
from services import catalog
from runtime import strategy
from workflow.delegation import LocalChatModel
from workflow.engine import PosterAgent
from workflow.imaging import TraceImageTool
from runtime.store import Store
from runtime.tasks import connection
from workflow.workers import LocalAgents

ROOT = "/internal/poster/tasks"
AUTH = {"X-Poster-Token": "t"*40, "X-Poster-Owner": "mall:123"}


class StrategyTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, POSTER_SERVICE_TOKEN=AUTH["X-Poster-Token"],
                                     POSTER_CATALOG="fixture", POSTER_IMAGE_MODE="trace"))
        self.store = Store(Path(tmp)/"pilot.sqlite")
        self.agent = PosterAgent(LocalAgents(), TraceImageTool())
        self.enterContext(patch.object(app, "services", return_value=(self.agent, self.store)))
        self.enterContext(patch("runtime.tasks.query_store", side_effect=lambda brief:
            catalog.query_store(brief.model_copy(update={"shop_id": "digital"}))))
        self.client = self.enterContext(TestClient(app.app))
        self.runner = app.app.state.runner
        self.req = dict(brief=dict(shop_id="market", poster_type="holiday", holiday="春节",
                                   product_ids=["nb32","h01"]), output="cover", preference="茶几上拜年")
        self.prompts = strategy.baseline() | strategy.common_baseline()

    def post(self, key="a", version=1, **changes):
        policy = dict(common_version=1, scene="holiday.cover", trace_id="c"*32, owner="mall:123",
                      strategy_version=version, prompts=self.prompts, digest=strategy.checksum(self.prompts))
        return self.client.post(ROOT, headers={**AUTH, "Idempotency-Key": key},
                                json={"request":dict(self.req, **changes), "context":policy})

    def finish(self, task, status="SUCCEEDED"):
        self.assertEqual(task.status_code, 202, task.text[:250])
        path = ROOT + "/" + task.json()["id"]
        self.runner.pool.submit(lambda: None).result(timeout=45)
        record = self.client.get(path, headers=AUTH).json()
        self.assertEqual(record["status"], status, record)
        return record

    def test_version_switch_owner_and_disable(self):
        first = self.finish(self.post())
        self.prompts["cover_skill"] = "动作构图"
        self.assertEqual(self.post(version=2).json()["strategy_version"], 1)
        self.assertEqual(self.post(preference="另一个要求").status_code,409)
        second = self.finish(self.post("b", 2))
        self.assertNotEqual(first["id"],second["id"])
        self.assertEqual(self.post("c",3).json()["id"],second["id"])
        off = self.finish(self.post("d",3,use_ecom_skills=False))
        self.prompts["cover_skill"] = "又改了"
        self.assertEqual(self.post("e",4,use_ecom_skills=False).json()["id"],off["id"])
        for record, expected in [(second, {"cover":"动作构图"}), (off,{})]:
            result = self.store.get(record["project_id"],1,owner="mall:123")[2]
            self.assertEqual(result.trace[0]["ecom_rules"], expected)
            self.assertEqual(result.trace[0]["strategy"]["version"],record["strategy_version"])
            self.assertEqual(self.client.get("/projects/"+record["project_id"]).status_code,404)
            path = ROOT+"/"+record["id"]
            for suffix in ("","/cover"):
                self.assertEqual(self.client.get(path+suffix).status_code,403)
                self.assertEqual(self.client.get(path+suffix,headers={**AUTH,"X-Poster-Owner":"mall:9"}).status_code,404)
            self.assertEqual(self.client.get(path+"/cover", headers=AUTH).status_code,204)
        self.assertEqual(self.post("x",ip_id="f"*32).status_code,422)
        self.prompts["copy"]="${unknown}"
        self.assertEqual(self.post("x").status_code,422)

    def test_actual_graph_receives_dynamic_templates(self):
        seen = {}
        original = LocalChatModel._generate
        def capture(model, messages, *args, **kwargs):
            data = json.loads(next(m.content for m in messages if isinstance(m,HumanMessage)))
            key = "planning" if data.get("task")=="planning" else model.role
            seen[key]=(next(m.content for m in messages if isinstance(m,SystemMessage)),data)
            return original(model,messages,*args,**kwargs)
        for key in self.prompts:
            self.prompts[key] = key + " ${poster_type} ${product_count}"
        with patch.object(LocalChatModel,"_generate",capture):
            self.finish(self.post())
        for key in ("planning","product","market","copy","visual","art_review"):
            self.assertIn(key+" holiday 2",seen[key][0])
        self.assertIn("task_copy holiday 2",seen["copy"][1]["campaign_task"])
        self.assertEqual(seen["visual"][1]["ecom_visual"],"cover_skill holiday 2")

    def test_restart_uses_snapshot(self):
        self.prompts["cover_skill"]="发布前"
        with patch.object(self.agent.image_tool, "mode", "live"), patch.object(
                self.agent, "originals", return_value=["fixture://nb32", "fixture://h01"]), patch.object(
                self.agent.image_tool,"render",side_effect=httpx.ReadTimeout("timeout")):
            task = self.finish(self.post(),"UNKNOWN")
        self.prompts["cover_skill"]="发布后"
        self.assertEqual(self.post("new", 2).json()["id"],task["id"])
        self.assertEqual(self.client.post(ROOT+"/"+task["id"]+"/resume",headers=AUTH).status_code,409)
        with connection(self.store.path,write=True) as db:
            db.execute("UPDATE tasks SET status='INTERRUPTED', inflight=0 WHERE id=?", (task["id"],))
        restored = self.finish(self.post(version=2))
        result = self.store.get(restored["project_id"],1,owner="mall:123")[2]
        self.assertEqual(result.trace[0]["ecom_rules"]["cover"],"发布前")

    def test_image_and_no_browser_proxy(self):
        png = ("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8A"
               "AQUBAScY42YAAAAASUVORK5CYII=")
        with patch.object(self.agent.image_tool, "render", return_value="data:image/png;base64," + png):
            task = self.finish(self.post())
        response = self.client.get(ROOT+"/"+task["id"]+"/cover", headers=AUTH)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, base64.b64decode(png))
        self.assertEqual(response.headers["content-type"], "image/png")
        self.assertEqual(self.client.get("/projects/"+task["project_id"]+"/versions/1/image").status_code,404)
        self.assertEqual(self.client.get("/mall-poster/tasks").status_code, 404)
        self.assertEqual(self.client.post("/mall-poster/tasks", json=self.req).status_code, 404)

    def test_concurrent_graphs(self):
        def run(i):
            token = strategy.current.set({**self.prompts, "cover_skill":str(i)})
            try:
                req = app.CreateRequest.model_validate(self.req)
                items = catalog.query_store(req.brief.model_copy(update={"shop_id":"digital"}))
                version,_ = self.agent.generate(req,prepared=(items, ["x","y"]))
                return version.trace[0]["ecom_rules"]["cover"]
            finally:
                strategy.current.reset(token)
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(list(pool.map(run,[1,2])), ["1","2"])
