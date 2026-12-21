"""Run from poster-demo with local market fixtures, Docker and Maven. No paid models."""
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from contextlib import ExitStack

import httpx

DEMO = Path(__file__).resolve().parents[1]
ROOT = DEMO.parent


def wait_ready(probe, seconds=180):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            if probe():
                return
        except (OSError, httpx.RequestError):
            pass
        time.sleep(1)
    raise TimeoutError("test dependency failed to start")


def container(stack, image, port, **cfg):
    name = "poster-it-" + secrets.token_hex(6)
    args = ["docker", "run", "--rm", "-d", "-p", "127.0.0.1::" + str(port), "--name", name]
    for key in cfg:
        args.extend(["-e", key])
    subprocess.run([*args, image], check=True, env={**os.environ, **cfg}, stdout=subprocess.DEVNULL)
    stack.callback(subprocess.run, ["docker", "stop", "-t", "3", name], stdout=subprocess.DEVNULL)
    bound = subprocess.check_output(["docker", "port", name, str(port)+"/tcp"]).decode().strip()
    return name, int(bound.split(":")[-1])


def main():
    import pika
    with ExitStack() as stack:
        temp = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        password = secrets.token_hex(20)
        rabbit, port = container(stack, "rabbitmq:3.13-alpine", 5672, RABBITMQ_DEFAULT_USER="poster",
                                 RABBITMQ_DEFAULT_PASS=password)
        mysql, sqlport = container(stack, "mysql:8.0", 3306, MYSQL_ROOT_PASSWORD=password, MYSQL_DATABASE="poster_it")
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            apiport = s.getsockname()[1]
        endpoint = "http://127.0.0.1:" + str(apiport)
        env = dict(os.environ, POSTER_DB=str(temp/"local.sqlite"), POSTER_AGENT_URL=endpoint,
                   POSTER_QUEUE_ENABLED="true", POSTER_QUEUE_IT="1", POSTER_CATALOG="mysql",
                   POSTER_LEASE_SECONDS="60", POSTER_TASK_RETRIES="3",
                   POSTER_IMAGE_MODE="trace", POSTER_AGENT_MODE="local", POSTER_VISION_REVIEW="0",
                   POSTER_SERVICE_TOKEN=secrets.token_hex(32), POSTER_WORKER_ALLOW_PAID="0",
                   POSTER_IT_PYTHON=sys.executable, POSTER_IT_DB_PORT=str(sqlport),
                   POSTER_QUEUE_NAME="poster.it", POSTER_IT_MQ_PORT=str(port), POSTER_IT_PASSWORD=password,
                   POSTER_WORKER_AMQP_URL=f"amqp://poster:{password}@127.0.0.1:{port}/%2F", PYTHONUTF8="1")
        with subprocess.Popen([sys.executable, "-m", "uvicorn", "app:app", "--port", str(apiport)],
                              cwd=DEMO, env=env) as server:
            try:
                def sql(data, quiet=False):
                    return subprocess.run(["docker", "exec", "-i", mysql, "sh", "-c",
                        'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql --default-character-set=utf8mb4 -uroot poster_it'],
                        input=data, stderr=subprocess.DEVNULL if quiet else None,
                        stdout=subprocess.DEVNULL).returncode == 0

                wait_ready(lambda: sql(b"SELECT 1;", True))
                for name in ("poster_strategy.sql","poster_prompts_v2.sql","poster_queue.sql"):
                    if not sql((ROOT/"db"/name).read_bytes()):
                        raise RuntimeError(name)
                if not sql(b"CREATE TABLE sys_user(id INT PRIMARY KEY); INSERT INTO sys_user VALUES(123);"):
                    raise RuntimeError("test user")
                wait_ready(lambda: httpx.get(endpoint+"/mode", trust_env=False).is_success)
                wait_ready(lambda: subprocess.run(["docker","exec",rabbit,"rabbitmq-diagnostics","-q","check_running"],
                    stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode==0)
                subprocess.run([shutil.which("mvn"),"-B","-ntp","-Dtest=PosterQueueTest,PosterStrategyTest","test"],
                               cwd=ROOT/"mall-server", env=env, check=True)
            finally:
                server.terminate()


def crash_after_checkpoint():
    sys.path.insert(0, str(DEMO))
    import queue_worker
    original = queue_worker.RemoteJournal.save

    def stop(self, key, value):
        original(self,key,value)
        if key == "解析需求":
            os._exit(73)

    queue_worker.RemoteJournal.save = stop
    queue_worker.main()


if __name__=="__main__":
    if sys.argv[1:] == ["--crash-worker"] and os.getenv("POSTER_QUEUE_IT") == "1":
        crash_after_checkpoint()
    else:
        main()
