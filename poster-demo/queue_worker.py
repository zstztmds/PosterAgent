"""One poster at a time per process. RabbitMQ is only the wakeup; Java owns the lease."""
import json
import logging
import os
import re
import threading
import time
from copy import copy
from pathlib import Path
from uuid import uuid4

import httpx
from dotenv import load_dotenv
from openai import APIError
from pydantic import BaseModel

from runtime import strategy
from workflow.contracts import CreateRequest, ProductFacts
from workflow.imaging import ImageRejected
from runtime.tasks import Journal, digest, runtime_components

log = logging.getLogger("poster.worker")


class LeaseLost(Exception):
    pass


class ConfigurationMismatch(Exception):
    pass


class RemoteJournal(Journal):
    """The initial claim returns a consistent set of all previously saved checkpoints."""

    def __init__(self, client, task, worker):
        self.client = client
        self.run = dict(task, worker=worker)
        self.saved = {}
        self.stop = threading.Event()

    def send(self, action, **kwargs):
        if self.stop.is_set():
            raise LeaseLost()
        response = self.client.post(action, json={**self.run, **kwargs})
        if response.status_code == 409:
            self.stop.set()
            raise LeaseLost()
        response.raise_for_status()
        data = response.json()
        if action != "claim" and data.get("ok") is not True:
            raise LeaseLost()
        return data

    def renew(self, seconds):
        while not self.stop.wait(min(10, seconds / 3)):
            try:
                self.send("heartbeat")
            except Exception:
                # Do not initiate another model call after an unconfirmed renewal.
                self.stop.set()
                log.warning("heartbeat lost task=%s", self.run["id"])
                return

    def read(self, key, schema):
        if self.stop.is_set():
            raise LeaseLost()
        if key not in self.saved:
            return None
        output = self.saved[key]
        return schema.model_validate(output) if issubclass(schema, BaseModel) else output

    def start(self, stage, paid=False):
        self.send("start", node=stage, paid=paid)

    def save(self, key, value):
        output = value.model_dump(mode="json") if isinstance(value, BaseModel) else value
        self.send("save", node=key, output=output)
        self.saved[key] = output


def failure_code(exc):
    if isinstance(exc, ConfigurationMismatch):
        return "CONFIG"
    if isinstance(exc, ImageRejected):
        return "RATE_LIMIT" if "HTTP 429" in str(exc) and "SetLimitExceeded" not in str(exc) else "REJECTED"
    if isinstance(exc, (httpx.HTTPError, APIError)):
        status = getattr(exc, "status_code", None) or getattr(getattr(exc, "response", None), "status_code", None)
        if status and 400 <= status < 500 and status not in (408, 429):
            return "REJECTED" if isinstance(exc, APIError) else "INVALID"
        return "TEMPORARY"
    return "INVALID" if isinstance(exc, ValueError) else "FAILED"


def execute(agent, journal, claim):
    payload = claim["payload"]
    policy = strategy.Strategy.model_validate(payload["context"])
    data = payload["snapshot"]
    req = CreateRequest.model_validate(data["request"])
    bound = policy.bind(req)
    if (claim["owner"] != policy.owner or digest(data) != claim["input_digest"]
            or data["runtime"] != digest(runtime_components(agent))
            or strategy.checksum(bound) != claim["effective_digest"]):
        raise ConfigurationMismatch()
    instance = copy(agent)
    instance.journal = journal
    items = [ProductFacts.model_validate(i) for i in data["items"]]
    token = strategy.current.set(bound)
    try:
        version, _ = instance.generate(req, prepared=(items, data["originals"]))
        version.trace[0]["strategy"] = dict(scene=policy.scene, version=policy.strategy_version, common_version=policy.common_version,
                                            trace_id=policy.trace_id, effective_digest=claim["effective_digest"])
        journal.send("finish", result=dict(image=version.image, spec=version.spec.model_dump(mode="json"),
                     trace=version.trace, review=version.review.model_dump(mode="json")))
    finally:
        strategy.current.reset(token)


def process(agent, journal, claim):
    journal.saved = claim["checkpoints"]
    heartbeat = threading.Thread(target=journal.renew, args=(claim["lease"],), daemon=True)
    heartbeat.start()
    try:
        execute(agent, journal, claim)
    except LeaseLost:
        log.warning("lease lost task=%s", journal.run["id"])
    except Exception as exc:
        log.warning("task=%s error=%s", journal.run["id"], type(exc).__name__)
        try:
            journal.send("fail", code=failure_code(exc))
        except Exception:
            # If the terminal write succeeded but its response was lost, the next write is fenced.
            # Otherwise the lease sweeper will recover the task.
            log.warning("failure report not confirmed task=%s", journal.run["id"])
    finally:
        journal.stop.set()
        heartbeat.join(timeout=2)


def consume(agent, client, params, queue, worker):
    import pika
    connection = pika.BlockingConnection(params)
    try:
        channel = connection.channel()
        channel.queue_declare(queue=queue, durable=True)
        while True:
            method, _, raw = channel.basic_get(queue, auto_ack=False)
            if not method:
                connection.process_data_events(time_limit=0.5)
                continue
            try:
                task = json.loads(raw)
                if (not isinstance(task, dict) or set(task) != {"id", "version"}
                        or not re.fullmatch("[0-9a-f]{32}", str(task["id"]))
                        or type(task["version"]) is not int or task["version"] < 1):
                    raise ValueError()
            except (ValueError, UnicodeError):
                channel.basic_reject(method.delivery_tag, requeue=False)
                log.warning("discarded invalid delivery")
                continue
            journal = RemoteJournal(client, task, worker)
            claim = journal.send("claim")
            if type(claim.get("claimed")) is not bool:
                raise LeaseLost()
            # A claimed task is now durably protected by a lease. On a lost response leave it unacked.
            channel.basic_ack(method.delivery_tag)
            if not claim["claimed"]:
                continue
            job = threading.Thread(target=process, args=(agent, journal, claim))
            job.start()
            try:
                while job.is_alive():
                    connection.process_data_events(time_limit=0.5)
            finally:
                job.join()
    finally:
        if connection.is_open:
            connection.close()


def main():
    import pika
    load_dotenv(Path(__file__).with_name(".env"))
    if not os.getenv("POSTER_WORKER_AMQP_URL") or len(os.getenv("POSTER_SERVICE_TOKEN", "")) < 32:
        raise SystemExit("请设置 POSTER_WORKER_AMQP_URL 和 POSTER_SERVICE_TOKEN")
    if (os.getenv("POSTER_AGENT_MODE") == "model" or os.getenv("POSTER_IMAGE_MODE") == "live") and (
            os.getenv("POSTER_WORKER_ALLOW_PAID") != "1"):
        raise SystemExit("当前配置会调用真实模型。模拟运行请显式设置 local 和 trace，付费运行需设置 POSTER_WORKER_ALLOW_PAID=1")
    from app import build_agent
    agent = build_agent()
    worker = uuid4().hex
    queue = os.getenv("POSTER_QUEUE_NAME", "mall.poster.v2")
    params = pika.URLParameters(os.environ["POSTER_WORKER_AMQP_URL"])
    url = os.environ["POSTER_MALL_URL"].rstrip("/") + "/internal/poster/worker/"
    with httpx.Client(base_url=url, headers={"X-Poster-Token": os.environ["POSTER_SERVICE_TOKEN"]},
                      timeout=30, trust_env=False) as client:
        while True:
            try:
                consume(agent, client, params, queue, worker)
            except (pika.exceptions.AMQPError, httpx.HTTPError, LeaseLost, ValueError, OSError) as exc:
                log.warning("worker=%s reconnect after %s", worker, type(exc).__name__)
                time.sleep(5)


if __name__ == "__main__":
    main()
