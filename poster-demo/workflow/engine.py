"""Parent workflow. No provider may edit authoritative store facts during revision."""
from dataclasses import dataclass, field, replace
from workflow import campaign

from services.catalog import product_image, query_monthly_ranking, query_store
from pydantic import ValidationError

from workflow.contracts import PATCHES, ArtReview, CampaignPlan, PatchReview, DesignSpec, GroupSceneOptions, PageSpec, Review
from runtime import strategy
from workflow.delegation import Batch, DelegationError, art_review, create_supervisor, delegate, model_stage, plan_campaign
from workflow.imaging import compose_prompt, decode_image, validate_copy_prices
from workflow.workers import check_edit_scope, flatten_patch, visual_rules, scene_schema


def dump(obj):
    return obj.model_dump(mode="json")


@dataclass
class Version:
    spec: DesignSpec | PageSpec
    image: str
    review: Review
    trace: list
    details: list["Version"] = field(default_factory=list)


class PosterAgent:
    max_art_rounds = 3
    max_reflections = 2
    max_patch_rounds = 3

    def __init__(self, agents, image_tool):
        self.agents = agents
        self.parent = create_supervisor(agents)
        self.image_tool = image_tool
        self.journal = None

    def step(self, key, schema, run, *, paid=False):
        if self.journal is None:
            return run()
        return self.journal.step(key, schema, run, paid=paid)

    def batch(self, tasks, prefix, *, patch=False):
        if self.journal is None:
            return delegate(self.parent, tasks, patch=patch)
        schemas = Batch(tasks, patch=patch)
        keys = {role: f"{prefix} · {role}" for role in tasks}
        results = {}
        for role, key in keys.items():
            saved = self.journal.read(key, schemas.schema(role))
            if saved is not None:
                results[role] = saved
        pending = {k:v for k,v in tasks.items() if k not in results}
        if pending:
            self.journal.start(prefix)
            def save(role, value):
                self.journal.save(keys[role], value)
            outputs = delegate(self.parent, pending, patch=patch, on_result=save)
            for role, value in outputs.items():
                # Some SDK versions return a Command instead of a ToolMessage.
                if self.journal.read(keys[role], schemas.schema(role)) is None:
                    save(role, value)
            results.update(outputs)
        return results

    def originals(self, req, items):
        originals = req.product_images or ([req.product_image] if req.product_image else [])
        if not originals:
            for p in items:
                try:
                    originals.append(product_image(p.image_ref) if self.image_tool.mode=="live" else p.image_ref)
                except ValueError:
                    if req.output!="cover":
                        raise
                    originals.append("")
        if req.product_image or req.product_images or self.image_tool.mode == "live":
            for image in originals:
                if not image and req.output=="cover":
                    continue
                decode_image(image)
        return originals

    def generate(self, req, *, showcase_items=None, ip_data=None, prepared=None):
        if prepared is None:
            items = showcase_items if showcase_items is not None else query_store(req.brief)
            originals = self.originals(req, items)
        else:
            items, originals = prepared
        multi = len(items) > 1
        if req.output != "single":
            return self.album(req, items, originals, ip_data, showcase_items is not None)
        original = originals if multi else originals[0]
        common = {"brief": dump(req.brief), "poster_type": req.brief.poster_type, "preference": req.preference}
        if multi:
            common["product_ids"] = [p.product_id for p in items]
        trace = [{"parent": "first", "brief": common["brief"], "preference": req.preference}]
        categories = dict.fromkeys(p.category for p in items)
        markets = [dump(query_monthly_ranking(k)) for k in categories]
        product_data = [dump(p) for p in items] if multi else dump(items[0])
        trace.append({"tool": "query_showcase" if showcase_items is not None else "query_store", "result": product_data})
        trace.extend({"tool": "query_monthly_ranking", "result": m} for m in markets)
        evidence = dict(common, facts=product_data, market_evidence=markets if multi else markets[0])
        spec = self.plan(evidence, trace, visual_rules(req.brief, req.use_ecom_skills))
        return self.render(spec, original, original, req.preference or "首版生成", trace), original

    def album(self, req, items, originals, ip_data, showcase):
        ip, photos = ip_data or (None,{})
        if (ip or {}).get("id") != req.ip_id:
            raise ValueError("请重新选择有效的 IP")
        brief = dump(req.brief)
        facts = [dump(p) for p in items]
        trace = [{"parent":"first","brief":brief,"preference":req.preference,"output_mode":req.output},
                 {"tool":"query_showcase" if showcase else "query_store","result":facts}]
        plan = self.step("解析需求", CampaignPlan, lambda: plan_campaign(
            self.parent, dict(preference=req.preference, names=[p.name for p in items], brief=brief)
        )) if req.preference else CampaignPlan()
        if any(point not in req.preference for point in plan.selling_points):
            raise DelegationError("前置规划未逐字引用商家的指定卖点，已停止生成")
        trace.append(dict(parent="planning",output=dump(plan),run_market=plan.run_market,default=not req.preference))
        markets = []
        if plan.run_market:
            markets = self.step("查询月榜", list, lambda: [
                dump(query_monthly_ranking(k)) for k in dict.fromkeys(p.category for p in items)])
            trace.extend({"tool":"query_monthly_ranking","result":m} for m in markets)
        evidence = dict(campaign=True, brief=brief, output=req.output, poster_type=req.brief.poster_type,
                        preference=req.preference, product_ids=[p.product_id for p in items], facts=facts,
                        market_evidence=markets, plan=dump(plan), ip=ip,
                        available_refs=[p.product_id for p,im in zip(items,originals,strict=True) if im])
        if ip:
            evidence["ip_requirement"] = (strategy.prompt("ip_requirement", campaign.IP_REQUIREMENT)
                                          + strategy.prompt("ip_review", campaign.IP_REVIEW))
        rules = dict(campaign.SKILLS) if req.use_ecom_skills is not False else {}
        if rules:
            rules = {k: strategy.prompt(k + "_skill", v) for k, v in rules.items()}
        if req.output == "cover":
            rules.pop("detail",None)
        specs = self.plan(evidence, trace, rules)
        for spec in specs:
            validate_copy_prices(spec)
        specs = [PageSpec.model_validate(s) for s in self.step(
            "组装设计稿", list, lambda: [dump(s) for s in specs])]
        catalog = dict(zip(evidence["product_ids"],originals,strict=True))
        versions = []
        for spec in specs:
            refs = [photos[k] for k in spec.ip_refs]+[catalog[k] for k in spec.product_refs]
            page_trace = trace if spec.page_no==1 else [{"parent":"detail","page":spec.page_no}]
            page_trace.append(dict(parent="references",ip=spec.ip_refs,products=spec.product_refs))
            versions.append(self.render(spec,refs,refs,"按本页设计生成",page_trace))
        return replace(versions[0],details=versions[1:]), originals

    def plan(self, evidence, trace, rules, frozen=None):
        """Each batch completes before its dependants start. Keep accepted outputs on retry."""
        trace[0].update(ecom_rules=rules, text_model=getattr(self.agents, "model", "local"))
        common = {k: evidence[k] for k in ("brief", "poster_type", "preference", "product_ids") if k in evidence}
        analyses = {"product": dict(common, tool_result=evidence["facts"]),
                    "market": dict(common, tool_result=evidence["market_evidence"])}
        album = evidence.get("campaign")
        editable = ["visual"] if frozen else ["product", "market", "copy", "visual"]
        if album and not evidence["market_evidence"]:
            editable.remove("market")
        outputs = {}
        if frozen:
            outputs.update(product=dump(frozen.product), market=dump(frozen.market), copy=dump(frozen.copy_design))
        pending = dict.fromkeys(editable)
        for attempt in range(1, self.max_art_rounds + 1):
            invalid = {}
            for stage, roles in (("analysis", ("product", "market")), ("design", ("copy", "visual"))):
                tasks = {}
                for role in roles:
                    if role not in pending:
                        continue
                    if album:
                        task = campaign.context_for(role,evidence)
                        if stage == "analysis":
                            task["tool_result"] = analyses[role]["tool_result"]
                        else:
                            task.update(facts=evidence["facts"],product=outputs["product"],market=outputs.get("market"))
                            if role == "visual" and rules:
                                task["ecom_visual"] = "\n".join(rules.values())
                    elif stage == "analysis":
                        task = analyses[role].copy()
                    else:
                        task = dict(common, facts=evidence["facts"], product=outputs["product"], market=outputs["market"])
                        if frozen:
                            task.update(copy=outputs["copy"], direction=dump(frozen.direction))
                        if role == "visual" and rules:
                            task["ecom_visual"] = "\n".join(rules.values())
                            if "shared-scene" in rules and scene_schema(common["preference"]) is GroupSceneOptions:
                                task["ecom_visual"] += "\n本次未指定主推款。每套方案每款 size=normal，任何字段均不分主次。"
                    if pending[role]:
                        task.update(previous_output=outputs[role], review_issues=pending[role])
                    tasks[role] = task
                if not tasks:
                    continue
                phase = "商品与市场分析" if stage == "analysis" else "文案与视觉设计"
                results = self.batch(tasks, f"{phase} · 第 {attempt} 轮")
                for role in tasks:
                    output = dump(results[role])
                    proposals = [c["design"] for c in output["concepts"]] if role == "visual" else [output]
                    if album and role == "visual":
                        for design in proposals:
                            reason = campaign.verify_refs(design,evidence)
                            if reason:
                                invalid[role] = [{"reason":reason,"suggestion":reason}]
                    elif role != "market" and any(set(p.get("products", {})) != set(common.get("product_ids", []))
                                                  for p in proposals):
                        if album:
                            invalid[role] = [{"reason":"商品 ID 未对齐","suggestion":"严格按 product_ids 补齐所有 ID，删除多余 ID"}]
                            outputs[role] = output
                            continue
                        raise DelegationError(f"{role} 返回的商品 ID 与选择不一致，已停止生图。")
                    outputs[role] = output
                    trace.append({"agent": role, "stage": stage, "attempt": attempt, "output": output})
                if invalid and stage=="analysis":
                    for downstream in ("copy","visual"):
                        if downstream in pending:
                            invalid[downstream] = pending[downstream]
                    break

            if invalid:
                trace.append({"parent":"reference_retry","attempt":attempt,"issues":invalid})
                pending = invalid
                if attempt == self.max_art_rounds:
                    raise DelegationError("商品或参考图 ID 连续校验失败，未生图")
                continue
            review = self.step(f"艺术总监审核 · 第 {attempt} 轮", ArtReview, lambda: art_review(
                self.parent, dict(evidence, **outputs, editable_roles=editable,
                                  previous_issues=pending if attempt > 1 else {})))
            trace.append({"parent": "art_review", "attempt": attempt, "output": dump(review)})
            if review.passed:
                if album:
                    return campaign.pages(evidence,outputs,review.selected_concept,review.direction)
                selected = outputs["visual"]["concepts"][review.selected_concept - 1]["design"]
                return DesignSpec(brief=common["brief"], facts=evidence["facts"], product=outputs["product"],
                                  market=outputs["market"], copy=outputs["copy"], visual=selected,
                                  direction=frozen.direction if frozen else review.direction)
            pending = {}
            for issue in review.issues:
                if issue.agent not in editable:
                    raise DelegationError("艺术总监要求修改对照实验中的冻结内容，已停止生图。")
                pending.setdefault(issue.agent, []).append(dump(issue))
        raise DelegationError(f"艺术总监连续 {self.max_art_rounds} 轮未通过，未生成图片。{review.reason}")

    def compare(self, project, version, original):
        """Freeze the first version's evidence, original photos, direction and copy."""
        spec = version.spec
        if isinstance(spec,PageSpec):
            raise ValueError("图集请用新建项目切换视觉规则")
        first = version.trace[0]
        if self.image_tool.mode == "live" and version.image.startswith("mock://"):
            raise ValueError("模拟项目没有真实海报，请先生成实图再对照")
        if not visual_rules(spec.brief, True):
            raise ValueError("当前单品非促销海报没有匹配的视觉规则")
        rules = visual_rules(spec.brief, not first.get("ecom_rules"))
        preference = first.get("preference", "")
        context = {k: v for k, v in dump(spec).items() if k not in ("copy", "visual", "product", "market")}
        context.update(poster_type=spec.brief.poster_type, preference=preference,
                       market_evidence=[e["result"] for e in version.trace if e.get("tool") == "query_monthly_ranking"])
        if len(spec.items) > 1:
            context["product_ids"] = [p.product_id for p in spec.items]
        trace = [{"parent": "first", "brief": context["brief"], "preference": preference,
                  "comparison_of": project}]
        candidate = self.plan(context, trace, rules, frozen=spec)
        return self.render(candidate, original, original, preference or "首版生成", trace)

    def revise_spec(self, spec, note, source, trace, objective=None, reflection=0):
        check_edit_scope(note)
        context = dict(dump(spec), poster_type=spec.brief.poster_type, feedback=note,
                       source=source, objective=objective or note)
        if hasattr(spec.copy_design,"products"):
            context["product_ids"] = [p.product_id for p in spec.items]
        trace.append({"parent": "revision", "source": source, "feedback": note})
        trace[-1]["text_model"] = getattr(self.agents, "model", "local")
        if getattr(spec, "ip_refs", None):
            context["ip_requirement"] = strategy.prompt("ip_requirement", campaign.IP_REQUIREMENT)
        pending = {role: context for role in PATCHES}
        patches = {}
        for attempt in range(1, self.max_patch_rounds + 1):
            prefix = f"第 {getattr(spec,'page_no',1)} 页 · 修订 {reflection} · 第 {attempt} 轮"
            results = self.batch(pending, prefix, patch=True)
            for role in pending:
                # Replace the whole rejected proposal. Omitted fields must not survive a retry.
                fields = results[role].model_dump(exclude_none=True)
                products = fields.pop("products", {})
                patches[role] = {k: v for k, v in fields.items() if v != context[role][k]}
                for pid, changes in products.items():
                    if pid not in context[role].get("products", {}):
                        raise DelegationError("子 Agent 返回了未选商品，已停止修图")
                    old = context[role]["products"][pid]
                    delta = {k: v for k, v in changes.items() if v != old[k]}
                    if delta:
                        patches[role].setdefault("products", {})[pid] = delta
                trace.append({"agent": role, "mode": "patch", "attempt": attempt, "output": patches[role]})
            try:
                with model_stage("修图审核"):
                    review = self.step(prefix+" · 增量审核", PatchReview, lambda: self.agents.run(
                        "patch_review", dict(context, patches=patches.copy())))
            except ValidationError as exc:
                raise DelegationError("父 Agent 审核结果格式无效，未合并修改。") from exc
            trace.append({"parent": "patch_review", "attempt": attempt, "output": dump(review)})
            if review.clarification:
                raise ValueError(review.clarification)
            if review.passed:
                updated = dump(spec)
                for role, changes in patches.items():
                    updated[role].update({k: v for k, v in changes.items() if k != "products"})
                    for pid, delta in changes.get("products", {}).items():
                        updated[role]["products"][pid].update(delta)
                approved = type(spec).model_validate(updated)
                trace.append({"parent": "merge", "fields": {r: list(flatten_patch(p)) for r, p in patches.items()},
                              "render_only": not any(patches.values())})
                return approved
            pending = {}
            for role in PATCHES:
                issues = [dump(issue) for issue in review.issues if issue.agent == role]
                if issues:
                    pending[role] = dict(context, previous_patches=patches.copy(), review_issues=issues)
        targets = "、".join(f"{issue.agent}.{issue.field}" for issue in review.issues)
        raise DelegationError(f"增量审核连续 {self.max_patch_rounds} 轮未通过（{targets}），已保留原版本。")

    def edit(self, previous, original, req):
        if isinstance(previous.spec,PageSpec):
            return self.edit_album(previous,original,req)
        if req.page not in (None,1):
            raise ValueError("单张海报只有第 1 页")
        return self.edit_page(previous,original,req)

    def edit_album(self, previous, originals, req):
        pages = [previous,*previous.details]
        changes = campaign.page_edits(req.feedback,req.page,len(pages))
        sources = dict(zip((p.product_id for p in previous.spec.items),originals,strict=True))
        for number,note in changes.items():
            current = pages[number-1]
            refs = [sources[k] for k in current.spec.product_refs]
            pages[number-1] = self.edit_page(current,refs,req.model_copy(update={"feedback":note}))
        return replace(pages[0],details=pages[1:])

    def edit_page(self, previous, original, req):
        if self.image_tool.mode == "live" and previous.image.startswith("mock://"):
            raise ValueError("该历史版本只有模拟记录，请先运行首轮生成真实海报")
        trace = []
        spec = self.revise_spec(previous.spec, req.feedback, req.source, trace)
        instruction = f"在上一版海报上修改：{req.feedback}。" + strategy.prompt("edit_scope", campaign.EDIT_SCOPE)
        return self.render(spec, previous.image, original, instruction, trace)

    def render(self, spec, reference, original, note, trace):
        baseline = reference
        objective = note
        corrections = []
        for attempt in range(self.max_reflections + 1):
            validate_copy_prices(spec)
            prefix = f"第 {getattr(spec,'page_no',1)} 页 · 第 {attempt+1} 轮"
            with model_stage(f"第 {spec.page_no} 页生图" if isinstance(spec, PageSpec) else "海报生图"):
                image = self.step(prefix+" · 生图", str, lambda: self.image_tool.render(reference, spec, note),
                                  paid=self.image_tool.mode == "live")
            trace.append({"tool": "image_edit", "mode": self.image_tool.mode,
                          "reference": (f"{len(reference)} 张参考图" if isinstance(reference,list) and isinstance(spec,PageSpec)
                                        else f"{len(reference)} 张商品原图" if isinstance(reference, list)
                                        else "supplied image bytes" if reference.startswith("data:") else reference),
                          "prompt": compose_prompt(spec, note, editing=not isinstance(reference, list))})
            with model_stage("成图质检"):
                review = self.step(prefix+" · 质检", Review, lambda: self.image_tool.review(
                    image, original, spec, note, baseline))
            trace.append({"quality": dump(review), "attempt": attempt + 1})
            # A comparison must not silently change the frozen copy or incur extra renders.
            if review.status != "failed" or attempt == self.max_reflections or trace[0].get("comparison_of"):
                return Version(spec, image, review, trace)
            reference = image
            spec = self.revise_spec(spec, review.feedback, "reflection", trace, objective=objective,
                                    reflection=attempt+1)
            corrections.append(review.feedback)
            note = "\n".join([f"商家本轮要求：{objective}", *[f"质检补正：{item}" for item in corrections]])
