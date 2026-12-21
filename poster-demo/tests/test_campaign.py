import base64
import io
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from fastapi.testclient import TestClient
import httpx
import app
from services import ip_vision
from workflow.campaign import page_edits
from workflow.contracts import CreateRequest, EditRequest, ProductFacts
from workflow.engine import PosterAgent
from workflow.imaging import TraceImageTool, RemoteImageTool
from runtime.store import Store
from workflow.workers import LocalAgents, ModelAgents


def pic(color):
    data = io.BytesIO()
    Image.new("RGB", (40, 32), color).save(data, "PNG")
    return "data:image/png;base64," + base64.b64encode(data.getvalue()).decode()


@patch.dict(os.environ, POSTER_CATALOG="fixture", POSTER_IMAGE_MODE="trace")
class CampaignTests(unittest.TestCase):
    def setUp(self):
        self.req = CreateRequest(
            brief=dict(poster_type="promotion", campaign_ids=["audio", "weekend"]),
            output="album",
            preference="主打性价比，标题押韵，背景深蓝",
        )
        self.agent = PosterAgent(LocalAgents(), TraceImageTool())
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(Path(temp.name) / "tmp.sqlite")
        self.client = TestClient(app.app)
        services = patch.object(app, "services", return_value=(self.agent, self.store))
        services.start()
        self.addCleanup(services.stop)

    def test_ip_isolation_validation_and_edits(self):
        create = dict(
            name="橘子", kind="宠物", description="橘猫", uploads=[pic("green"), pic("blue")], main=1
        )
        with patch("services.ip_vision.validate_photos") as model:
            ip = self.client.post("/ips", json=create).json()
            endpoint = "/ips/" + ip["id"]
            ids = [p["id"] for p in ip["photos"]]
            self.assertEqual(ip["main_id"], ids[1])
            change = dict(create, keep=ids, uploads=[pic("red")], revision=1)
            ip = self.client.put(endpoint, json=change).json()
            self.assertEqual(model.call_count, 2)
            self.assertEqual(list(model.call_args_list[0].args[0]), [1, 2])
            self.assertEqual(list(model.call_args.args[0]), [3])
            self.assertEqual(self.client.put(endpoint, json=dict(change, uploads=[])).status_code, 422)
        other = TestClient(app.app)
        self.assertEqual(other.get("/ips").json(), [])
        self.assertEqual(other.get(endpoint + "/photos/" + ids[0]).status_code, 404)
        self.assertEqual(other.delete(endpoint).status_code, 404)
        payload = dict(self.req.model_dump(mode="json"), ip_id=ip["id"])
        self.assertEqual(other.post("/projects", json=payload).status_code, 404)
        with patch("workflow.engine.query_monthly_ranking", side_effect=AssertionError):
            r = self.client.post("/projects", json=payload)
        self.assertEqual(r.status_code, 201, r.text[:250])
        v = r.json()
        self.assertIn(ip["main_id"], v["spec"]["ip_refs"])
        self.assertNotIn("base64", r.text)
        self.assertFalse(v["details"][0]["spec"]["ip_refs"])
        url = "/projects/" + v["id"]
        self.assertEqual(other.get(url).status_code, 404)
        self.assertEqual(self.client.get(url).json(), v)
        edited = self.client.post(
            url + "/edits", json=dict(base_version=1, page=2, feedback="耳机放大")
        ).json()
        self.assertEqual(v["image"], edited["image"])
        self.assertNotEqual(v["details"][0]["image"], edited["details"][0]["image"])
        self.assertEqual(self.client.get(url + "/versions/1").json(), v)
        self.assertEqual(self.client.delete(endpoint).status_code, 200)
        self.assertEqual(self.client.get(endpoint + "/photos/" + ids[0]).status_code, 404)

    def test_ip_update_rechecks_type_and_preserves_old_profile_on_failure(self):
        create = dict(name="测试", kind="人物", description="示例", uploads=[pic("red"), pic("blue")])
        with patch("services.ip_vision.validate_photos") as check:
            info = self.client.post("/ips", json=create).json()
            endpoint = "/ips/" + info["id"]
            a, b = [p["id"] for p in info["photos"]]
            change = dict(create, keep=[a,b], uploads=[], notes={b:"主讲人"}, main=1, revision=1)
            saved = self.client.put(endpoint, json=change).json()
            self.assertEqual(saved["main_id"], b)
            self.assertEqual(saved["photos"][1]["note"], "主讲人")
            change.update(revision=2, kind="宠物")
            self.assertEqual(TestClient(app.app).put(endpoint, json=change).status_code, 404)
            duplicate = dict(change, uploads=[pic("white"),pic("blue")])
            self.assertEqual(self.client.put(endpoint, json=duplicate).status_code, 422)
            check.assert_called_once()
            check.side_effect = ValueError("主体类型不符")
            self.assertEqual(self.client.put(endpoint, json=change).status_code, 422)
            self.assertEqual(list(check.call_args.args[0]), [1,2])
            self.assertEqual(check.call_args.args[1], "宠物")
            rejected = dict(change,kind="人物",keep=[a],uploads=[pic("green")],name="未通过")
            self.assertEqual(self.client.put(endpoint, json=rejected).status_code, 422)
            self.assertEqual(list(check.call_args.args[0]), [2])
            self.assertEqual(self.client.get("/ips").json(), [saved])
            self.assertEqual(self.client.get(endpoint+"/photos/"+b).status_code, 200)
            with closing(sqlite3.connect(self.store.path)) as db, db:
                self.assertEqual(db.execute("SELECT count(*) FROM ip_photos").fetchone()[0], 2)
                saved.pop("verified")
                saved["photos"][0]["tags"] = {"姿态":"站立"}
                db.execute("UPDATE ip_profiles SET info=?", (json.dumps(saved),))
            self.assertNotIn("tags", self.client.get("/ips").json()[0]["photos"][0])
            check.side_effect = None
            res = self.client.put(endpoint, json=dict(change,kind="人物"))
            self.assertTrue(res.json()["verified"])
            self.assertEqual(list(check.call_args.args[0]), [1,2])

    @patch.dict(os.environ, POSTER_AGENT_MODE="model", POSTER_TEXT_BASE_URL="https://api.deepseek.com",
                POSTER_TEXT_MODEL="deepseek-flash", POSTER_TEXT_KEY="dummy")
    def test_ip_batch_requires_one_positive_check_per_photo(self):
        create = dict(name="测试",kind="人物",description="个人照片",uploads=[pic("red"),pic("blue")])
        a = dict(id=1,passed=True,reason="")
        b = dict(id=2,passed=True,reason="")
        with patch("runtime.strategy.tools", return_value={"ip_check":ip_vision.PROMPT}), patch("services.ip_vision.httpx.post") as post:
            answer = {"content": json.dumps({"results":[a,dict(b,passed=False,reason="请换成单人照片")]})}
            post.return_value.json.return_value = {"choices":[{"message":answer}]}
            self.assertTrue(self.client.get("/mode").json()["ip_vision"])
            rejected = self.client.post("/ips",json=create)
            self.assertEqual(rejected.status_code,422)
            self.assertIn("第 2 张：请换成单人照片", rejected.json()["detail"])
            post.assert_called_once()
            payload = post.call_args.kwargs["json"]
            self.assertEqual(payload["model"], "deepseek-flash")
            blocks = payload["messages"][1]["content"]
            self.assertEqual(sum(x["type"]=="image_url" for x in blocks),2)
            self.assertIn("人物必须是单人照片",payload["messages"][0]["content"])
            self.assertIn("多只宠物",payload["messages"][0]["content"])
            self.assertNotIn("个人照片",str(payload))
            for invalid in ([a], [a,a], [a,dict(b,id=3)], [a,dict(b,passed="true")], [a,dict(b,reason="主体模糊")]):
                answer["content"] = json.dumps({"results":invalid})
                self.assertEqual(self.client.post("/ips",json=create).status_code,503)
            post.side_effect = httpx.ReadTimeout("timeout")
            self.assertEqual(self.client.post("/ips",json=create).status_code,503)
            post.side_effect = None
            post.reset_mock()
            with patch.dict(os.environ, POSTER_AGENT_MODE="local"):
                self.assertEqual(self.client.post("/ips",json=create).status_code,503)
            with patch.dict(os.environ, POSTER_TEXT_BASE_URL="https://example.com"):
                self.assertFalse(ip_vision.enabled())
            post.assert_not_called()
            self.assertEqual(self.client.get("/ips").json(),[])
            with closing(sqlite3.connect(self.store.path)) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM ip_photos").fetchone()[0],0)
            answer["content"] = json.dumps({"results":[b,a]})
            saved = self.client.post("/ips",json=create)
            self.assertEqual(saved.status_code,201)
            self.assertTrue(saved.json()["verified"])
            self.assertNotIn("tags",saved.json()["photos"][0])

    def test_pagination_and_reuse(self):
        ids = list(map(str, range(10)))
        items = [
            ProductFacts(
                product_id=k,
                name="商品" + k,
                category="海鲜水产",
                specs=["冷冻"],
                image_ref="fixture",
                selling_price_yuan="19.90",
            )
            for k in ids
        ]
        req = CreateRequest(brief=dict(poster_type="recommendation", product_ids=ids), output="album")
        v, original = self.agent.generate(req, showcase_items=items)
        self.assertEqual([len(p.spec.items) for p in v.details], [4, 4, 2])
        self.assertEqual([i for p in v.details for i in p.spec.product_refs], ids)
        self.assertEqual(sum(t.get("agent") == "market" for t in v.trace), 1)
        self.assertTrue(v.trace[2]["default"])
        edit = self.agent.edit(
            v, original, EditRequest(base_version=1, feedback="首图背景换深蓝，第三张#4放大")
        )
        self.assertEqual(edit.spec.visual.palette, "深蓝")
        self.assertEqual(edit.details[1].spec.visual.products["4"].size, "large")
        self.assertEqual(edit.details[0], v.details[0])
        self.assertEqual(edit.details[2], v.details[2])
        with self.assertRaises(ValueError):
            page_edits("第五张标题改成其他", 1, 4)

    def test_ip_reselection_only_retry_visual(self):
        ip = dict(id="b" * 32, main_id="p", photos=[dict(id="p"), dict(id="q"), dict(id="r")])
        req = self.req.model_copy(
            update={"ip_id": ip["id"], "output": "cover", "preference": "面向年轻用户，背景深蓝"}
        )
        run = self.agent.agents.run
        seen = []

        def invalid_first(role, data):
            if role in ("product", "market", "copy"):
                self.assertNotIn("ip", data)
            result = run(role, data)
            if role == "visual":
                self.assertIn("清晰露脸", data["campaign_task"])
                seen.append(data["ip"])
                if len(seen) == 1:
                    result.concepts[0].design.ip_refs = ["wrong"]
            return result

        with patch.object(self.agent.agents, "run", side_effect=invalid_first):
            v, _ = self.agent.generate(req, ip_data=(ip, dict(p="one", q="two", r="three")))
        self.assertEqual(seen, [ip, ip])
        self.assertTrue(v.trace[2]["run_market"])
        self.assertEqual(sum(t.get("agent") == "copy" for t in v.trace), 1)
        self.assertNotIn("wrong", v.spec.ip_refs)
        self.assertFalse(v.details)

    def test_published_ip_rule_reaches_visual_director_and_cover_only(self):
        from runtime import strategy
        from workflow import engine
        rule = "测试版专属出镜要求"
        prompts = strategy.baseline() | strategy.common_baseline() | {"ip_requirement":rule}
        ip = dict(id="a"*32, main_id="p", photos=[dict(id="p")])
        req = self.req.model_copy(update={"ip_id": ip["id"], "use_ecom_skills":False})
        token = strategy.current.set(prompts)
        try:
            with patch.object(self.agent.agents, "run", wraps=self.agent.agents.run) as run, patch(
                    "workflow.engine.art_review", wraps=engine.art_review) as review:
                version, _ = self.agent.generate(req, ip_data=(ip, {"p":"ref"}))
                visual = next(c.args[1] for c in run.call_args_list if c.args[0] == "visual")
                self.assertIn(rule, visual["campaign_task"])
                self.assertIn(rule, review.call_args.args[1]["ip_requirement"])
                self.assertIn(rule, version.trace[-2]["prompt"])
                self.assertNotIn("清晰露脸", version.trace[-2]["prompt"])
                self.assertNotIn(rule, version.details[0].trace[-2]["prompt"])
        finally:
            strategy.current.reset(token)

    def test_single_item_detail_revision(self):
        req = CreateRequest(brief=dict(poster_type="promotion", campaign_id="audio"), output="album")
        v, original = self.agent.generate(req)
        result = self.agent.edit(v, original, EditRequest(base_version=1, feedback="耳机放大", page=2))
        self.assertEqual(result.details[0].spec.visual.products["h01"].size, "large")
        self.assertEqual(result.image, v.image)

    @patch.dict(os.environ, POSTER_IMAGE_PROVIDER="ark", POSTER_IMAGE_MODEL="fake", ARK_API_KEY="fake")
    def test_ark_references_and_text_only(self):
        photos = {"p": pic("white"), "q": pic("black"), "r": pic("red")}
        ip = dict(id="a" * 32, main_id="q", photos=[dict(id=k) for k in photos])
        self.agent.image_tool = RemoteImageTool(None)
        originals = [pic("yellow"), pic("blue")]
        req = self.req.model_copy(update={"ip_id": ip["id"], "product_images": originals})
        with patch("workflow.imaging.httpx.post") as send:
            send.return_value.json.return_value = {"data": [{"b64_json": pic("green").split(",")[1]}]}
            v, raw = self.agent.generate(req, ip_data=(ip, photos))
            first, detail = [call.kwargs["json"] for call in send.call_args_list]
            self.assertEqual(first["image"], [photos["q"], photos["p"], *originals])
            self.assertIn("清晰露脸", first["prompt"])
            self.assertNotIn("清晰露脸", detail["prompt"])
            self.assertNotIn("5999", first["prompt"])
            self.assertEqual(detail["image"], originals)
            self.assertIn("5999", detail["prompt"])
            self.agent.edit(v, raw, EditRequest(base_version=1, feedback="背景换黑金"))
            self.assertEqual(send.call_count, 3)
            self.assertEqual(send.call_args.kwargs["json"]["image"], v.image)
            self.agent.generate(
                req.model_copy(update={"ip_id": None, "preference": "不用商品图", "output": "cover"})
            )
            self.assertNotIn("image", send.call_args.kwargs["json"])

    @patch.dict(os.environ, POSTER_TEXT_BASE_URL="https://api.deepseek.com",
                POSTER_TEXT_MODEL="deepseek-flash", POSTER_TEXT_KEY="dummy")
    def test_visual_invalid_json_retry_pairs_calls_and_keeps_ip(self):
        requests = []
        ip = dict(id="a"*32, main_id="main", photos=[dict(id="main",tags={}, note="")])

        def respond(client, request, **kwargs):
            body = json.loads(request.content)
            requests.append(body)
            self.assertEqual([t["function"]["name"] for t in body["tools"]], ["CampaignOptions"])
            messages = body["messages"]
            context = json.loads(messages[1]["content"])
            if len(requests) == 1:
                args = ['{"concepts":[', '{"concepts": "bad"quote"}']
            else:
                self.assertEqual([m["role"] for m in messages[2:]], ["assistant", "tool", "tool"])
                self.assertEqual([m["tool_call_id"] for m in messages[3:]], ["id-1-0", "id-1-1"])
                self.assertTrue(all("JSON" in m["content"] for m in messages[3:]))
                args = [LocalAgents().run("visual", context).model_dump_json()]
            calls = [dict(id=f"id-{len(requests)}-{i}", type="function",
                          function=dict(name="CampaignOptions",arguments=a)) for i,a in enumerate(args)]
            return httpx.Response(200, request=request, json=dict(
                id="mock",object="chat.completion",created=1,model="mock",
                choices=[dict(index=0,finish_reason="tool_calls",
                              message=dict(role="assistant",content=None,tool_calls=calls))]))

        from workflow.delegation import create_supervisor, delegate
        task = dict(campaign=True, poster_type="promotion", preference="", ip=ip,
                    facts=[dict(category="海鲜水产")], available_refs=["46"])
        with patch.object(httpx.Client, "send", autospec=True, side_effect=respond):
            result = delegate(create_supervisor(ModelAgents()), {"visual":task})
        self.assertEqual(len(requests), 2)
        self.assertEqual(result["visual"].concepts[0].design.ip_refs, ["main"])

    @patch.dict(
        os.environ,
        POSTER_TEXT_KEY="mock",
        POSTER_TEXT_MODEL="mock",
        POSTER_TEXT_BASE_URL="https://test.invalid",
    )
    def test_live_tool_contracts_and_routing(self):
        seen = {}
        roles = {
            "CampaignPlan": "planning",
            "CampaignAnalysis": "product",
            "CampaignCopy": "copy",
            "CampaignOptions": "visual",
            "ArtReview": "art_review",
        }

        def respond(client, request, **kwargs):
            payload = json.loads(request.content)
            (name,) = [t["function"]["name"] for t in payload["tools"]]
            context = json.loads(payload["messages"][-1]["content"])
            seen[name] = context
            output = LocalAgents().run(roles[name], context).model_dump(mode="json")
            call = dict(
                id="call-" + name, type="function", function=dict(name=name, arguments=json.dumps(output))
            )
            return httpx.Response(
                200,
                request=request,
                json=dict(
                    id="test",
                    object="chat.completion",
                    model="mock",
                    created=1,
                    choices=[
                        dict(
                            index=0,
                            message=dict(role="assistant", content=None, tool_calls=[call]),
                            finish_reason="tool_calls",
                        )
                    ],
                ),
            )

        with patch.object(httpx.Client, "send", autospec=True, side_effect=respond):
            agent = PosterAgent(ModelAgents(), TraceImageTool())
            v, _ = agent.generate(self.req)
        self.assertEqual(set(seen), set(roles))
        self.assertNotIn("深蓝", json.dumps(seen["CampaignCopy"], ensure_ascii=False))
        self.assertNotIn("押韵", json.dumps(seen["CampaignOptions"], ensure_ascii=False))
        self.assertEqual(len(v.details), 1)
        self.assertTrue(v.trace[2]["output"]["selling_points"])
