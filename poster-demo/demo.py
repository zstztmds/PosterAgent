"""Run a complete local planning and revision example without credentials."""
import os


def main():
    os.environ.update(POSTER_CATALOG="fixture", POSTER_AGENT_MODE="local",
                      POSTER_IMAGE_MODE="trace", POSTER_SERVICE_TOKEN="")
    from workflow.contracts import CreateRequest, EditRequest
    from workflow.engine import PosterAgent
    from workflow.imaging import TraceImageTool
    from workflow.workers import LocalAgents

    agent = PosterAgent(LocalAgents(), TraceImageTool())
    cover, originals = agent.generate(CreateRequest(
        brief=dict(poster_type="promotion", campaign_id="audio"), output="album"))
    updated = agent.edit(cover, originals, EditRequest(
        base_version=1, page=2, feedback="耳机放大"))
    print("离线演示 · 仅生成设计方案")
    print("封面文案", cover.spec.copy_design.model_dump(exclude_none=True))
    print("详情页修改后耳机尺寸", updated.details[0].spec.visual.products["h01"].size)
    print("保留原封面", cover.image == updated.image)


if __name__ == "__main__":
    main()
