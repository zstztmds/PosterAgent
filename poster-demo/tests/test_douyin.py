"""Exercise OAuth and image input with a simulated provider, no external model calls."""
import os
import base64
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import httpx
from fastapi.testclient import TestClient

import app
from services import douyin
from io import BytesIO
from PIL import Image
from workflow.engine import PosterAgent
from workflow.imaging import TraceImageTool, decode_image
from runtime.store import Store
from workflow.workers import LocalAgents


class ImageProbe(TraceImageTool):
    mode = "live"

    def render(self, reference, spec, note):
        originals = reference if isinstance(reference, list) else [reference]
        for image in originals:
            decode_image(image)
        self.last = originals
        return originals[0]


PID = "9876543210987654321"
SECOND = "9876543210987654322"
CDN = "https://p6-aio.ecombdimg.com/obj/temai/"


def product(pid=PID, price=690):
    return dict(product_id=int(pid), title="薯片 70g" if pid == PID else "奶糖 227g",
                promotion_id=99, price=price, hide_status=False, cover=CDN + pid)


class ShowcaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.images = ImageProbe()
        cls.agent = PosterAgent(LocalAgents(), cls.images)

    def setUp(self):
        self.client = TestClient(app.app, base_url="https://poster.example")
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = Store(Path(folder.name)/"test.sqlite")
        for p in (
            patch.dict(os.environ, DOUYIN_CLIENT_KEY="example", DOUYIN_CLIENT_SECRET="test-secret",
                       DOUYIN_REDIRECT_URI="https://poster.example/douyin/callback", POSTER_IMAGE_MODE="live"),
            patch("runtime.strategy.managed", return_value=False),
            patch.object(app, "services", return_value=(self.agent, self.store)),
            patch.dict(douyin._sessions, clear=True), patch.dict(douyin._pending, clear=True)
        ):
            p.start()
            self.addCleanup(p.stop)
        self.scope = douyin.SCOPE
        self.uid = "private-user"
        self.pages = {1:[product(),dict(product("321"), hide_status=True)],2:[product(SECOND, 2390)]}
        self.brief = dict(shop_id="douyin", poster_type="recommendation", product_id=PID)
        self.post = patch("services.douyin.httpx.post", side_effect=self.provider)
        self.mock_post = self.post.start()
        self.addCleanup(self.post.stop)

    def provider(self, url, **kwargs):
        if url == douyin.TOKEN:
            self.assertEqual(kwargs["data"], dict(client_key="example",client_secret="test-secret",
                                                 grant_type="authorization_code",code="sample-code"))
            data = dict(access_token="private-token", open_id=self.uid, expires_in=3600,
                        scope="user_info," + self.scope, error_code=0)
        else:
            self.assertEqual(url, douyin.LIST)
            self.assertEqual(kwargs["headers"], {"access-token":"private-token"})
            self.assertEqual(kwargs["params"]["open_id"], self.uid)
            self.assertEqual(kwargs["json"]["page_size"],20)
            data = dict(error_code=0,total=21,results=self.pages[kwargs["json"]["page"]])
        return httpx.Response(200, json={"data":data},request=httpx.Request("POST",url))

    def start(self):
        response = self.client.get("/douyin/authorize", follow_redirects=False)
        self.assertEqual(response.status_code,303)
        url = urlsplit(response.headers["location"])
        self.assertEqual(url.hostname, "open.douyin.com")
        query = parse_qs(url.query)
        self.assertEqual(query["scope"],[douyin.SCOPE])
        return {"code":"sample-code","state":query["state"][0]}

    def login(self):
        result = self.client.get("/douyin/callback",params=self.start(),follow_redirects=False)
        self.assertEqual(result.status_code,303)
        self.assertEqual(result.headers["location"],"/")
        self.assertTrue(self.client.get("/douyin/status").json()["connected"])

    def test_unconfigured_never_falls_back(self):
        with patch.dict(os.environ, DOUYIN_CLIENT_SECRET=""):
            self.assertTrue(self.client.get("/douyin/status").json()["problem"])
            self.assertEqual(self.client.get("/douyin/authorize").status_code,503)
            self.assertEqual(self.client.get("/douyin/products").status_code,401)
            self.assertEqual(self.client.post("/projects",json={"brief":self.brief}).status_code,401)
            self.mock_post.assert_not_called()

    def test_state_and_scope(self):
        params = self.start()
        self.assertEqual(self.client.get("/douyin/callback",params=dict(params,state="fake")).status_code,400)
        self.mock_post.assert_not_called()
        self.scope="user_info"
        r = self.client.get("/douyin/callback",params=params,follow_redirects=False)
        self.assertEqual(r.headers["location"],"/?oauth=scope")
        self.assertEqual(self.client.get("/douyin/products").status_code,401)
        self.assertEqual(self.client.get("/douyin/callback",params=params).status_code,400)

    def test_snapshot_and_owner(self):
        self.login()
        data = self.client.get("/douyin/products").json()
        self.assertTrue(data["more"])
        self.assertEqual(list(data["products"]),[PID])
        self.assertEqual(data["products"][PID]["price"],"6.90")
        self.assertFalse(self.client.get("/douyin/products?page=2").json()["more"])
        brief = dict(shop_id="douyin",poster_type="recommendation",product_ids=[SECOND,PID])
        def stream(method,url,**kwargs):
            self.assertFalse(kwargs["follow_redirects"])
            self.assertNotIn("headers",kwargs)
            fmt = "JPEG" if url == CDN+PID else "PNG"
            data = BytesIO()
            Image.new("RGB", (16, 16), "blue").save(data, format=fmt)
            return httpx.Response(200,headers={"Content-Type":"image/" + fmt.lower()},content=data.getvalue(),
                                  request=httpx.Request("GET",url))
        from contextlib import nullcontext
        with patch("services.douyin.httpx.stream",side_effect=lambda *a,**kw:nullcontext(stream(*a,**kw))):
            result=self.client.post("/projects",json={"brief":brief})
        self.assertEqual(result.status_code,201,result.text[:200])
        self.assertEqual([decode_image(i)[0] for i in self.images.last],["image/png","image/jpeg"])
        facts=result.json()["spec"]["facts"]
        self.assertEqual([p["product_id"] for p in facts],[SECOND,PID])
        self.assertEqual(facts[0]["selling_price_yuan"],"23.90")
        self.assertIsNone(facts[0]["offer_yuan"])
        self.assertEqual(facts[0]["period"],"")
        for secret in ("private-token","private-user",CDN,"test-secret"):
            self.assertNotIn(secret,result.text)
        path="/projects/"+result.json()["id"]
        self.assertEqual(self.client.get(path).status_code,200)
        self.assertEqual(self.client.post(path+"/edits",json={"base_version":1,"feedback":"背景换深蓝"}).status_code,200)
        self.client.post("/douyin/disconnect")
        self.assertEqual(self.client.get(path).status_code,404)
        self.uid="second-account"
        self.login()
        for suffix in ("","/versions/1","/versions/1/image"):
            self.assertEqual(self.client.get(path+suffix).status_code,404)
        self.assertEqual(self.client.post(path+"/compare").status_code,404)
        self.uid="private-user"
        self.login()
        self.assertEqual(self.client.get(path).json()["version"],2)

    def test_stale_or_unknown(self):
        self.login()
        self.assertEqual(self.client.post("/projects",json={"brief":self.brief}).status_code,422)
        self.client.get("/douyin/products")
        for rows in ([product(price=890)],[]):
            self.pages[1]=rows
            self.assertEqual(self.client.post("/projects",json={"brief":self.brief}).status_code,409)
        with patch("services.douyin._post",return_value={"results":[product(price=0)],"total":1}):
            self.assertIsNone(self.client.get("/douyin/products").json()["products"][PID]["price"])

    def test_reject_non_cdn(self):
        self.login()
        for url in ("https://127.0.0.1/a",CDN.replace(".com/",".com.example/"),"https://p.ecombdimg.com@localhost/"):
            self.pages[1]=[dict(product(),cover=url)]
            self.assertEqual(self.client.get("/douyin/products").json()["products"][PID]["image"],"")
            self.assertEqual(self.client.post("/projects",json={"brief":self.brief}).status_code,422)

    def test_sample_input(self):
        self.assertEqual(len(self.client.get("/douyin/products?sample=true").json()["products"]),5)
        body={"brief":dict(shop_id="showcase-demo",poster_type="recommendation",product_id="101")}
        data = BytesIO()
        Image.new("RGB", (16, 16), "red").save(data, format="PNG")
        photo = "data:image/png;base64," + base64.b64encode(data.getvalue()).decode()
        with patch("services.douyin.product_image", return_value=photo):
            r=self.client.post("/projects",json=body)
        self.assertEqual(r.status_code,201,r.text[:300])
        self.assertIn("好物推荐",r.json()["spec"]["copy"]["headline"])
        self.assertTrue(self.client.get(r.json()["image"]).content)
        self.mock_post.assert_not_called()
