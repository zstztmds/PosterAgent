"""Exercise the real graph and HTTP task API without calling paid services."""

import os
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

import app
from workflow.engine import PosterAgent
from workflow.imaging import TraceImageTool, ImageRejected
from runtime.store import Store
from runtime.tasks import connection
from workflow.workers import LocalAgents


class Tasks(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, POSTER_CATALOG="fixture", POSTER_IMAGE_MODE="trace"))
        self.store = Store(Path(temp) / "tasks.sqlite")
        self.agent = PosterAgent(LocalAgents(), TraceImageTool())
        self.enterContext(patch.object(app, "services", return_value=(self.agent, self.store)))
        self.client = self.enterContext(TestClient(app.app))
        self.client.get("/ips")
        self.runner = app.app.state.runner
        self.body = dict(
            brief=dict(poster_type="promotion", campaign_ids=["audio", "weekend"]), output="album"
        )

    def post(self, token="a", path="/tasks", body=None):
        r = self.client.post(path, headers={"Idempotency-Key": token}, json=body or self.body)
        self.assertEqual(r.status_code, 202, r.text[:250])
        return r.json()["id"]

    def finish(self, task, status="SUCCEEDED"):
        self.runner.pool.submit(lambda: None).result(timeout=45)
        record = self.client.get("/tasks/" + task).json()
        self.assertEqual(record["status"], status, record)
        return record

    def test_replay_force_and_edit(self):
        first = self.post()
        self.assertEqual(first, self.post("b"))
        record = self.finish(first)
        self.assertTrue(record["completed"])
        self.assertEqual(first, self.post("c"))
        self.assertEqual(
            self.client.post(
                "/tasks", headers={"Idempotency-Key": "a"}, json=dict(self.body, preference="test")
            ).status_code,
            409,
        )
        url = "/projects/" + record["project_id"] + "/tasks"
        edit = dict(base_version=1, page=2, feedback="耳机放大")
        changed = self.post("d", url, edit)
        self.assertEqual(self.finish(changed)["result_version"], 2)
        self.assertEqual(self.post("e", url, edit), changed)
        self.assertEqual(self.finish(self.post())["result_version"], 1)
        other = self.post("f", "/tasks?force=true")
        self.assertNotEqual(first, other)
        self.assertEqual(self.post("f", "/tasks?force=true"), other)
        self.finish(other)
        foreign = TestClient(app.app)
        self.assertEqual(foreign.get("/tasks/" + first).status_code, 404)
        self.assertEqual(foreign.post("/tasks/" + first + "/resume").status_code, 404)
        self.assertEqual(foreign.get("/tasks?shop=digital").json(), [])
        self.assertEqual(len(self.client.get("/tasks?shop=digital").json()), 3)

    def test_studio_create_and_edit_resolve_current_policy(self):
        from runtime import strategy
        prompts = strategy.baseline() | strategy.common_baseline()
        prompts.update(image_cover="封面 V2", image_detail="详情 V2", detail_skill="详情规则")
        def read(scene):
            return dict(scene=scene, prompts=prompts.copy(), strategy_version=2, common_version=3,
                        digest=strategy.checksum(prompts))
        with patch("runtime.strategy.managed", return_value=True), patch("runtime.strategy._read", side_effect=read) as fetch:
            first = self.finish(self.post())
            self.assertEqual(first["common_version"], 3)
            project = first["project_id"]
            version = self.store.get(project, 1)[2]
            self.assertIn("封面 V2", version.trace[-2]["prompt"])
            self.assertIn("详情 V2", version.details[0].trace[-2]["prompt"])
            self.assertEqual(version.trace[0]["ecom_rules"]["detail"], "详情规则")
            prompts["image_edit"] = "编辑 V3"
            self.assertEqual(self.post(), first["id"])
            self.assertEqual(fetch.call_count, 1)
            edit = dict(base_version=1, page=2, feedback="耳机放大")
            self.finish(self.post("edit", "/projects/" + project + "/tasks", edit))
            self.assertEqual(fetch.call_count, 2)
            updated = self.store.get(project, 2)[2]
            self.assertIn("编辑 V3", updated.details[0].trace[-2]["prompt"])
            self.assertEqual(version.trace, updated.trace)
            self.assertNotEqual(version.trace[0]["strategy"], updated.details[0].trace[0]["strategy"])
            fetch.side_effect = strategy.PolicyUnavailable("策略服务不可用")
            failed = self.client.post("/tasks", headers={"Idempotency-Key":"retry"}, json=self.body)
            self.assertEqual(failed.status_code, 503)

    def test_concurrent_submissions_share_one_render_per_page(self):
        tool = self.agent.image_tool
        with patch.object(tool, "render", wraps=tool.render) as render:
            with ThreadPoolExecutor(max_workers=4) as submitters:
                tasks = list(submitters.map(self.post, ["a", "a", "b", "c"]))
            self.assertEqual(len(set(tasks)), 1)
            self.finish(tasks[0])
            self.assertEqual(render.call_count, 2)

    def test_recover_after_image_saved_and_before_review(self):
        tool = self.agent.image_tool
        with patch.object(tool, "render", wraps=tool.render) as render:
            with patch.object(tool, "review", side_effect=httpx.ReadTimeout("review")):
                task = self.post()
                self.finish(task, "FAILED")
            self.client.post("/tasks/" + task + "/resume").raise_for_status()
            self.finish(task)
            self.assertEqual([c.args[1].page_no for c in render.call_args_list], [1, 2])

    def test_recover_after_restart_without_repeating_cover_or_text(self):
        render = self.agent.image_tool.render
        pages = []

        def fail_second(ref, spec, note):
            pages.append(spec.page_no)
            if len(pages) == 2:
                raise ImageRejected("已拒绝")
            return render(ref, spec, note)

        with patch.object(self.agent.image_tool, "render", side_effect=fail_second):
            task = self.post()
            self.finish(task, "FAILED")
            with connection(self.store.path, write=True) as db:
                db.execute("UPDATE tasks SET status='RUNNING',inflight=0")
            self.runner.close()
            self.runner = app.app.state.runner = app.TaskRunner(self.agent, self.store, app.upstream_detail)
            self.finish(task, "INTERRUPTED")
            with patch.object(LocalAgents, "run", side_effect=AssertionError("text rerun")):
                self.assertEqual(task, self.post("retry"))
                self.finish(task)
            self.assertEqual(pages, [1, 2, 2])

    def test_unknown_needs_confirmation(self):
        with patch.object(self.agent, "originals", return_value=["first", "second"]), patch.object(
            self.agent.image_tool, "mode", "live"
        ), patch.object(self.agent.image_tool, "render", side_effect=httpx.ReadTimeout("offline")) as call:
            task = self.post()
            self.finish(task, "UNKNOWN")
            self.assertEqual(task, self.post("retry"))
            url = "/tasks/" + task + "/resume"
            self.assertEqual(self.client.post(url).status_code, 409)
            self.assertEqual(call.call_count, 1)
        self.assertEqual(self.client.post(url + "?confirm=true").status_code, 202)
        self.finish(task)

    def test_sibling_checkpoint(self):
        run = LocalAgents.run
        calls = []

        def fail_market(agent, role, *args, **kwargs):
            calls.append(role)
            if role == "market" and calls.count(role) == 1:
                for _ in range(100):
                    with connection(self.store.path) as db:
                        if db.execute("SELECT 1 FROM checkpoints WHERE node LIKE '% · product'").fetchone():
                            break
                    time.sleep(0.03)
                raise httpx.ReadTimeout("offline")
            return run(agent, role, *args, **kwargs)

        with patch.object(LocalAgents, "run", fail_market):
            task = self.post()
            self.finish(task, "FAILED")
            self.client.post("/tasks/" + task + "/resume")
            self.finish(task)
        self.assertEqual(calls.count("market"), 2)
        self.assertEqual(calls.count("product"), 1)
