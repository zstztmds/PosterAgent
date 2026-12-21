import json
import unittest
from unittest.mock import Mock, patch

import httpx

from workflow.contracts import CampaignPlan
from workflow.imaging import ImageRejected, ImageServiceError
from queue_worker import RemoteJournal, LeaseLost, failure_code, process


class QueueWorkerTests(unittest.TestCase):
    def setUp(self):
        self.events = []

        def handle(req):
            self.events.append((req.url.path, json.loads(req.content)))
            return httpx.Response(200,json={"ok":True})

        self.client = self.enterContext(httpx.Client(base_url="http://worker/", transport=httpx.MockTransport(handle)))
        self.journal = RemoteJournal(self.client, dict(id="a"*32, version=7), "w")

    def test_saved_step_skips_even_a_paid_call(self):
        plan = self.journal.step("plan", CampaignPlan, CampaignPlan)
        self.assertEqual(plan, self.journal.step("plan", CampaignPlan, self.fail))
        self.journal.step("image", str, lambda:"image-bytes", paid=True)
        self.assertEqual(self.journal.step("image", str, self.fail, paid=True), "image-bytes")
        self.assertEqual([p for p,_ in self.events],["/start","/save","/start","/save"])
        self.assertTrue(self.events[2][1]["paid"])
        self.assertTrue(all(event["version"]==7 and event["worker"]=="w" for _,event in self.events))

    def test_stale_execution_cannot_start_a_model(self):
        with patch.object(self.client,"post",return_value=httpx.Response(409)):
            with self.assertRaises(LeaseLost):
                self.journal.step("image",str,self.fail,paid=True)
        self.assertTrue(self.journal.stop.is_set())

    def test_failure_report_never_forwards_payload(self):
        with patch("queue_worker.execute",side_effect=httpx.ReadTimeout("sensitive payload")):
            process(Mock(), self.journal, dict(lease=15,checkpoints={}))
        self.assertEqual(self.events[0][1]["code"],"TEMPORARY")
        self.assertNotIn("sensitive",str(self.events))
        self.assertEqual(failure_code(ImageRejected("HTTP 429")), "RATE_LIMIT")
        self.assertEqual(failure_code(ImageRejected("HTTP 402")), "REJECTED")
        self.assertNotEqual(failure_code(ImageServiceError("ambiguous")), "REJECTED")
