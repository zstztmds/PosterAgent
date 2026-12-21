"""Read published policies through Java and render a disposable, offline trace."""
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from runtime import strategy

if __name__ == "__main__":
    os.environ.update(POSTER_AGENT_MODE="local", POSTER_IMAGE_MODE="trace", POSTER_CATALOG="fixture")
    for scene in sorted(strategy.SCENES):
        brief = SimpleNamespace(poster_type=scene.split(".")[0], selection=[1, 2])
        policy = strategy.resolve(brief, "browser:mock")
        print(scene, policy.strategy_version, policy.common_version, len(policy.prompts),
              "matches initial import", policy.prompts == strategy.baseline() | strategy.common_baseline())
    print("tools match initial import", strategy.tools() == strategy.tools_baseline())
    from fastapi.testclient import TestClient
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["POSTER_DB"] = tmp + "/isolated.sqlite"
        import app
        with TestClient(app.app) as client:
            client.get("/ips")

            def submit(path, body, key):
                r = client.post(path, json=body, headers={"Idempotency-Key": key})
                assert r.status_code == 202, r.status_code
                app.app.state.runner.pool.submit(lambda: None).result(timeout=60)
                task = client.get("/tasks/" + r.json()["id"]).json()
                print(key, task["status"], task["strategy_version"], task["common_version"])
                assert task["status"] == "SUCCEEDED"
                return task["project_id"]

            pid = submit("/tasks", dict(brief=dict(poster_type="promotion", campaign_ids=["audio", "weekend"]),
                                        output="album"), "create")
            submit("/projects/" + pid + "/tasks", dict(base_version=1, page=2, feedback="耳机放大"), "edit")
