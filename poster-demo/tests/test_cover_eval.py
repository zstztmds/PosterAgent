"""No credentials, network, or real poster database required."""

import base64
from contextlib import closing, redirect_stdout, redirect_stderr
from io import BytesIO, StringIO
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from dataclasses import replace

from PIL import Image
from pydantic import ValidationError

from cover_eval.__main__ import main
from cover_eval.judge import Judge, Review, WEIGHTS, messages, validate_pair
from cover_eval.samples import read_sample, available, open_source
from cover_eval.results import report


def picture(color):
    data = BytesIO()
    Image.new("RGB", (16, 16), color).save(data, "PNG")
    return "data:image/png;base64," + base64.b64encode(data.getvalue()).decode()


def reply(n=8):
    return dict(
        first_impression="主题突出",
        ratings={k: dict(score=n, evidence="顶部大字清晰") for k in WEIGHTS},
        hard_errors=[],
        issues=[],
    )


class CoverEvalTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.src = folder / "data.sqlite"
        self.dst = folder / "eval.sqlite"
        self.enterContext(
            patch.dict(
                "os.environ",
                POSTER_DB=str(self.src),
                POSTER_EVAL_DB=str(self.dst),
                POSTER_EVAL_OWNER="",
                POSTER_EVAL_MODEL="test-model",
                POSTER_EVAL_BASE_URL="https://test.invalid/v1",
                POSTER_EVAL_KEY="unit-test-only",
            )
        )
        from runtime import strategy
        self.enterContext(patch("runtime.strategy.tools", return_value=strategy.tools_baseline()))
        self.post = self.enterContext(patch("cover_eval.judge.httpx.post"))
        self.a, self.b, self.ip = "a" * 32, "b" * 32, "c" * 32
        spec = dict(
            page_kind="cover",
            brief=dict(poster_type="promotion", shop_id="seafood"),
            facts=[dict(name="虾仁", image_ref="not-for-judge")],
            copy=dict(headline="secret prompt"),
        )
        first = [
            dict(parent="first", preference="海蓝色"),
            dict(parent="art_review", output="secret prompt"),
        ]
        edits = [
            dict(parent="revision", source="user", feedback="背景改白"),
            dict(parent="revision", source="reflection", feedback="secret prompt"),
        ]
        with closing(sqlite3.connect(self.src)) as db, db:
            db.executescript(
                """
                CREATE TABLE versions(project,number INTEGER,spec,image,trace,PRIMARY KEY(project,number));
                CREATE TABLE showcase_owners(project, owner);
                CREATE TABLE ip_profiles(id,owner);
                CREATE TABLE ip_photos(profile,id,data);
            """
            )
            rows = [
                (self.a, 1, spec, picture("blue"), first),
                (self.a, 2, spec, picture("white"), edits),
                (self.a, 3, spec, picture("white"), edits),
                (self.b, 1, spec, picture("red"), first),
                (self.b, 2, spec, "mock://test", first),
                (self.ip, 1, dict(spec, ip_id="id", ip_refs=["ref"]), picture("green"), first),
            ]
            db.executemany(
                "INSERT INTO versions VALUES(?,?,?,?,?)",
                [(p, v, json.dumps(s), i, json.dumps(t)) for p, v, s, i, t in rows],
            )
            db.execute("INSERT INTO showcase_owners VALUES(?,?)", (self.ip, "private"))
            db.execute("INSERT INTO ip_profiles VALUES('id','private')")
            db.execute("INSERT INTO ip_photos VALUES('id','ref',?)", (picture("orange"),))
        with open_source(self.src) as db:
            self.first = read_sample(db, self.a + "@1")
            self.other = read_sample(db, self.b + "@1")

    def cli(self, *args):
        with patch("sys.argv", ["cover_eval", *args]), redirect_stdout(
            StringIO()
        ) as out, redirect_stderr(StringIO()):
            main()
            return json.loads(out.getvalue())

    def respond(self, data):
        self.post.return_value.json.return_value = {
            "choices": [{"message": {"content": json.dumps(data)}}]
        }

    def test_local_web_evaluation(self):
        from fastapi.testclient import TestClient
        from types import SimpleNamespace
        from app import app

        runner = SimpleNamespace(store=SimpleNamespace(path=self.src))
        self.enterContext(patch.object(app.state, "runner", runner, create=True))
        url = "http://127.0.0.1:8819"
        client = TestClient(app, base_url=url, client=("127.0.0.1", 42000))
        path = "/dev/eval"
        self.assertEqual(client.get(path).status_code, 200)
        examples = client.get(path + "/examples").json()
        self.assertEqual(len(examples), 12)
        self.assertNotIn("image_ref", examples[0])
        self.assertEqual(client.get(path + "/examples/not-a-case/cover").status_code, 404)
        self.assertEqual(TestClient(app, base_url=url).get(path + "/data").status_code, 404)
        self.assertEqual(len(client.get(path + "/data").json()["samples"]), 4)
        self.assertEqual(client.get(path + "/sample/" + self.first.key).json()["brief"], self.first.brief)
        self.assertEqual(client.get(path + "/sample/" + self.ip + "@1?private=true").status_code, 422)
        body = dict(keys=[self.first.key], mode="run")
        headers = {"X-Cover-Eval": "1", "Origin": url}
        self.assertEqual(client.post(path + "/runs", json=body).status_code, 403)
        self.assertEqual(
            client.post(
                path + "/runs", headers=dict(headers, Origin="https://outside.invalid"), json=body
            ).status_code,
            403,
        )
        self.post.assert_not_called()
        self.respond(reply(9))
        r = client.post(path + "/runs", headers=headers, json=body)
        self.assertEqual(r.status_code, 202, r.text)
        run = r.json()["id"]
        self.assertEqual(client.get(path + "/data").json()["history"][0]["id"], run)
        result = client.get(path + "/runs/" + run)
        self.assertEqual(result.json()["summary"]["mean_score"], 90)
        self.assertEqual(result.json()["cases"][0]["result"]["uncertainties"], [])
        current = client.get(path + "/runs/" + run + "?v=2")
        self.assertNotIn("uncertainties", current.text)
        self.assertEqual(current.json()["summary"], result.json()["summary"])
        self.assertNotIn("unit-test-only", result.text)
        self.assertEqual(self.post.call_count, 1)
        self.respond(dict(A=reply(9), B=reply(7), preference="A", reason="标题清楚"))
        pair = dict(keys=[self.first.key, self.other.key], mode="compare")
        pair_id = client.post(path + "/runs", headers=headers, json=pair).json()["id"]
        pair_path = path + "/runs/" + pair_id
        reviews = client.get(pair_path).json()["cases"][0]["result"]["reviews"]
        self.assertEqual([r["uncertainties"] for r in reviews.values()], [[], []])
        self.assertNotIn("uncertainties", client.get(pair_path + "?v=2").text)
        self.assertEqual(self.post.call_count, 2)
        client.cookies.clear()
        self.assertEqual(client.get(path + "/runs/" + run).status_code, 404)

    def test_deepseek_fallback_sends_image(self):
        with patch.dict(
            "os.environ",
            POSTER_EVAL_BASE_URL="",
            POSTER_EVAL_MODEL="",
            POSTER_EVAL_KEY="",
            POSTER_TEXT_BASE_URL="https://api.deepseek.com",
            POSTER_TEXT_KEY="test-only",
            POSTER_TEXT_MODEL="deepseek-flash",
        ):
            self.respond(reply())
            Judge().evaluate(self.first)
            self.assertEqual(self.post.call_count, 1)
            self.assertEqual(self.post.call_args.args[0], "https://api.deepseek.com/chat/completions")
            payload = self.post.call_args.kwargs["json"]
            self.assertEqual(payload["model"], "deepseek-flash")
            self.assertEqual(payload["messages"][1]["content"][-1]["image_url"]["url"], self.first.cover)
            with patch.dict("os.environ", POSTER_EVAL_BASE_URL="https://test.invalid"):
                with self.assertRaises(ValueError):
                    Judge()

    def test_cover_history_and_blind_input(self):
        with open_source(self.src) as db:
            with self.assertRaises(sqlite3.OperationalError):
                db.execute("DELETE FROM versions")
            self.assertEqual(len(available(db, shop="seafood")), 4)
            current = read_sample(db, self.a + "@3")
            self.assertEqual(current.brief["cover_edits"], ["背景改白"])
            self.assertEqual(self.first.brief["cover_edits"], [])
            self.assertEqual(current.brief["preference"], "海蓝色")
            payload = json.dumps(messages(current))
            for secret in ("secret prompt", "not-for-judge", self.a, "seafood"):
                self.assertNotIn(secret, payload)
            with self.assertRaises(ValueError):
                read_sample(db, self.b + "@2")
        self.cli("preview", self.first.key)
        self.post.assert_not_called()
        self.assertFalse(self.dst.exists())

    def test_private_photos_require_owner(self):
        with open_source(self.src) as db:
            for owner in ("", "someone"):
                with self.assertRaises(ValueError):
                    read_sample(db, self.ip + "@1", owner)
            sample = read_sample(db, self.ip + "@1", "private")
            self.assertEqual(sample.references, (picture("orange"),))
            self.assertNotIn("base64", json.dumps(sample.snapshot()))

    def test_thresholds_and_errors(self):
        self.assertEqual(Review.model_validate(reply(7)).result()["verdict"], "建议优化")
        self.assertEqual(Review.model_validate(reply(9)).result()["verdict"], "通过")
        data = reply(10)
        data["ratings"]["attention"]["score"] = 0
        self.assertEqual(Review.model_validate(data).result()["score"], 75)
        self.assertEqual(
            Review.model_validate(dict(reply(10), hard_errors=["错价"])).result()["verdict"], "返工"
        )
        self.assertNotIn("uncertainties", messages(self.first)[0]["content"])
        with self.assertRaises(ValidationError):
            Review.model_validate(reply(11))

    def test_legacy_reports_keep_scores_without_manual_review(self):
        self.respond(dict(A=reply(9), B=reply(7), preference="A", reason="标题清楚"))
        run = self.cli("compare", self.first.key, self.other.key)["run"]
        with closing(sqlite3.connect(self.dst)) as db, db:
            data = json.loads(db.execute("SELECT result FROM eval_results").fetchone()[0])
            for review in data["reviews"].values():
                review.update(verdict="待复核", uncertainties=["看不出净含量"])
            db.execute("UPDATE eval_results SET result=?", (json.dumps(data),))
        updated = report(self.dst, run)
        self.assertEqual(updated["summary"]["pass_rate"], 0.5)
        self.assertEqual(updated["summary"]["mean_score"], 80)
        self.assertNotIn("待复核", json.dumps(updated, ensure_ascii=False))
        self.assertNotIn("uncertainties", json.dumps(updated))
        self.assertEqual(self.post.call_count, 1)

    def test_pair_order_and_request_count(self):
        self.respond(dict(A=reply(9), B=reply(7), preference="A", reason="标题清楚"))
        with patch("cover_eval.judge.secrets.randbelow", return_value=1):
            result = self.cli("compare", self.first.key, self.other.key)
        self.assertEqual(self.post.call_count, 1)
        self.assertEqual(result["summary"]["pair_rates"]["second"], 1)
        self.assertEqual(result["cases"][0]["result"]["winner"], self.other.key)
        self.assertEqual(result, report(self.dst, result["run"]))
        self.assertNotIn("base64", json.dumps(result))

    def test_reject_mismatched_pairs(self):
        with self.assertRaises(ValueError):
            validate_pair(self.first, replace(self.other, brief={}))
        with self.assertRaises(ValueError):
            validate_pair(self.first, self.first)
        self.post.assert_not_called()

    def test_batch_metrics_and_no_retries_on_bad_json(self):
        self.post.return_value.json.side_effect = [
            {"choices": [{"message": {"content": json.dumps(data)}}]} for data in (reply(9), reply(12))
        ]
        with self.assertRaises(SystemExit):
            self.cli("run", self.first.key, self.other.key)
        self.assertEqual(self.post.call_count, 2)
        with closing(sqlite3.connect(self.dst)) as db:
            run = db.execute("SELECT id FROM eval_runs").fetchone()[0]
        summary = self.cli("report", run)["summary"]
        self.assertEqual((summary["successful"], summary["failed"], summary["mean_score"]), (1, 1, 90))
        self.assertEqual(self.post.call_count, 2)
