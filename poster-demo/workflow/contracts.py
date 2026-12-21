"""Validated inputs, four worker outputs, and the versioned poster contract."""
from datetime import date
from decimal import Decimal
from typing import Annotated, Generic, Literal, TypeVar, Union

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints, model_validator


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, serialize_by_alias=True)


Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
Worker = Literal["copy", "visual"]
MAX_PRODUCTS = 18
Selection = Annotated[list[Text], Field(min_length=1, max_length=MAX_PRODUCTS)]


class ShopBrief(Contract):
    # Legacy notebook projects predate the shop selector.
    shop_id: str = Field(default="digital", pattern=r"^[a-z0-9_-]{1,32}$")

    @property
    def selection(self):
        if isinstance(self, Promotion):
            return self.campaign_ids or [self.campaign_id]
        return self.product_ids or [self.product_id]

    @model_validator(mode="after")
    def check_selection(self):
        one, many = ((self.campaign_id, self.campaign_ids) if isinstance(self, Promotion)
                     else (self.product_id, self.product_ids))
        if bool(one) == bool(many) or len(set(self.selection)) != len(self.selection):
            raise ValueError("请选择不重复的商品或场次，单选和多选字段不能混用")
        return self


class Promotion(ShopBrief):
    poster_type: Literal["promotion"]
    campaign_id: Text | None = None
    campaign_ids: Selection | None = None


class ProductBrief(ShopBrief):
    product_id: Text | None = None
    product_ids: Selection | None = None


class Recommendation(ProductBrief):
    poster_type: Literal["recommendation"]


class Launch(ProductBrief):
    poster_type: Literal["launch"]
    launch_date: date


class Brand(ProductBrief):
    poster_type: Literal["brand"]
    brand_theme: Text


class Holiday(ProductBrief):
    poster_type: Literal["holiday"]
    holiday: Text


Brief = Annotated[Union[Promotion, Recommendation, Launch, Brand, Holiday], Field(discriminator="poster_type")]


class CreateRequest(Contract):
    brief: Brief
    output: Literal["single", "album", "cover"] = "single"
    ip_id: str | None = Field(default=None, pattern="^[0-9a-f]{32}$")
    use_ecom_skills: StrictBool | None = Field(default=None, description="省略时仅多商品默认启用场景 Skill")
    preference: str = Field(default="", max_length=1000)
    # Optional base64 data URL supplied by the caller for real image editing.
    product_image: str | None = Field(default=None, max_length=12_000_000)
    product_images: list[Annotated[str, Field(max_length=12_000_000)]] | None = Field(
        default=None, min_length=1, max_length=MAX_PRODUCTS)

    @model_validator(mode="after")
    def check_images(self):
        if self.output == "single" and (self.ip_id or len(self.brief.selection) > 6):
            raise ValueError("旧版单图仅支持 1–6 款商品，使用 IP 或更多商品请选择图集或封面")
        if self.product_image and (self.product_images or len(self.brief.selection) != 1):
            raise ValueError("多商品请按商品顺序提供原图，或使用商城原图")
        if self.product_images and len(self.product_images) != len(self.brief.selection):
            raise ValueError("上传图片数量必须和商品数量一致")
        return self


class EditRequest(Contract):
    base_version: int = Field(ge=1)
    page: int | None = Field(default=None, ge=1)
    feedback: Text
    source: Literal["user", "reflection"] = "user"


class ProductFacts(Contract):
    shop_name: str = ""
    product_id: Text
    name: Text
    category: Text
    specs: list[Text]
    image_ref: Text
    original_price_yuan: Decimal | None = Field(default=None, ge=0)
    selling_price_yuan: Decimal | None = Field(default=None, gt=0)
    campaign_name: str = ""
    offer_yuan: Decimal | None = Field(default=None, gt=0)
    period: str = ""


class MarketFacts(Contract):
    category: Text
    month: Text
    angles: list[Text]
    source: Text


class ProductAnalysis(Contract):
    selling_points: list[Text] = Field(min_length=1, max_length=5)
    fact_basis: list[Text] = Field(min_length=1, max_length=5)


class MarketAnalysis(Contract):
    audience: Text
    marketing_angles: list[Text] = Field(max_length=5)
    evidence_limit: Text


class CopyDesign(Contract):
    headline: Text
    subheading: Text
    cta: Text


class VisualDesign(Contract):
    palette: Text
    composition: Text
    lighting: Text
    price_emphasis: Literal["normal", "large"]
    aspect_ratio: Literal["2:3"] = "2:3"


class Direction(Contract):
    focus: Text
    audience: Text


class MultiAnalysis(Contract):
    products: dict[Text, ProductAnalysis]


class ItemCopy(Contract):
    selling_point: Text


class ItemVisual(Contract):
    size: Literal["normal", "large", "small"]
    position: Text


class MultiCopy(CopyDesign):
    products: dict[Text, ItemCopy]


Layout = Literal["free", "scene", "catalog"]


class MultiVisual(VisualDesign):
    layout: Layout = Field(default="free", description="scene 同场景合影，catalog 清单，free 自由构图")
    products: dict[Text, ItemVisual]


class SceneVisual(MultiVisual):
    """首轮场景设计必须明确选择构图。旧版本仍可通过 MultiVisual 读取。"""
    layout: Literal["scene", "catalog"] = Field(description="默认 scene，商家明确要求清单时才用 catalog")


class GroupSceneVisual(SceneVisual):
    """商家未要求主推任何单品，所有 size 必须为 normal，禁止自行指定主推。"""
    @model_validator(mode="after")
    def group_only(self):
        if any(item.size != "normal" for item in self.products.values()):
            raise ValueError("未指定主推款。所有 size 必须为 normal，构图及位置也不得指定主推或次推。")
        return self


Design = TypeVar("Design", bound=VisualDesign)


class Concept(Contract, Generic[Design]):
    theme: Text
    creative_idea: Text
    design: Design


class Options(Contract, Generic[Design]):
    concepts: list[Concept[Design]] = Field(min_length=3, max_length=3)

    @model_validator(mode="after")
    def distinct(self):
        for values in ([c.theme for c in self.concepts], [c.design.composition for c in self.concepts]):
            if len({v.casefold() for v in values}) != 3:
                raise ValueError("三个候选方案需要不同的主题和构图")
        return self


class VisualOptions(Options[VisualDesign]):
    pass


class MultiVisualOptions(Options[MultiVisual]):
    pass


class SceneOptions(Options[SceneVisual]):
    pass


class GroupSceneOptions(Options[GroupSceneVisual]):
    pass


class Instructions(Contract):
    product: str = ""
    market: str = ""
    copywriting: str = ""
    visual: str = ""


class CampaignPlan(Contract):
    selling_points: list[Text] = Field(default_factory=list, max_length=10,
        description="仅摘录用户已指定的实质卖点原文；受众、风格、主推商品和泛泛要求突出卖点均不算")
    global_constraints: list[Text] = Field(default_factory=list)
    instructions: Instructions = Field(default_factory=Instructions)

    @property
    def run_market(self):
        return not self.selling_points


class CampaignAnalysis(MultiAnalysis):
    common_features: list[Text]
    unsupported_claims: list[Text] = Field(description="无法由商品事实支撑的具体宣传承诺，禁止写入成品")


class CampaignCopy(MultiCopy):
    detail_heading: Text


class CampaignDesign(Contract):
    palette: Text
    typography: Text
    composition: Text = Field(description="封面主视觉和主体动作，不逐项标价")
    lighting: Text
    product_refs: list[Text] = Field(description="封面采用的商品参考图 ID，可全选、部分或空数组")
    ip_refs: list[Text] = Field(max_length=3, description="已启用 IP 时包含主图 ID 和可选辅助图 ID，否则 []")
    ip_role: str = Field(description="人物/宠物在封面的角色、姿态或造型，未启用时为空")
    detail_layout: Text
    price_style: Text
    products_per_page: int = Field(ge=1, le=6)


class CampaignOptions(Options[CampaignDesign]):
    pass


CAMPAIGN_OUTPUTS = {"product": CampaignAnalysis, "market": MarketAnalysis,
                    "copy": CampaignCopy, "visual": CampaignOptions}


class PageSpec(Contract):
    brief: Brief
    page_kind: Literal["cover", "detail"]
    page_no: int
    facts: list[ProductFacts]
    direction: Direction
    typography: Text
    copy_design: CopyDesign | MultiCopy = Field(alias="copy")
    visual: VisualDesign | MultiVisual
    price_style: str = ""
    product_refs: list[Text]
    ip_id: str | None = None
    ip_refs: list[Text] = Field(default_factory=list)
    ip_role: str = ""

    @property
    def items(self):
        return self.facts

    @model_validator(mode="after")
    def page_fields(self):
        ids = [p.product_id for p in self.facts]
        if not ids or not set(self.product_refs) <= set(ids):
            raise ValueError("参考图不在本页商品中")
        detail = self.page_kind == "detail"
        if detail and (self.ip_refs or self.product_refs != ids):
            raise ValueError("详情图必须使用本页商品原图")
        for part in (self.copy_design, self.visual):
            if set(getattr(part, "products", {})) != (set(ids) if detail else set()):
                raise ValueError("页面设计与商品范围不符")
        return self


class ArtIssue(Contract):
    agent: Literal["product", "market", "copy", "visual"]
    reason: Text
    suggestion: Text


class ArtReview(Contract):
    passed: StrictBool
    reason: Text
    selected_concept: int | None = Field(default=None, strict=True, ge=1, le=3, description="从 1 开始的方案序号")
    direction: Direction | None = None
    issues: list[ArtIssue] = Field(default_factory=list, max_length=8)

    @model_validator(mode="after")
    def decision(self):
        if self.passed:
            if self.selected_concept is None or self.direction is None or self.issues:
                raise ValueError("通过须选取一个方案并填写营销方向，issues 为空")
        elif not self.issues or self.selected_concept is not None or self.direction is not None:
            raise ValueError("退回须指定责任角色和修改建议，不得选定方案或营销方向")
        return self


MULTI_OUTPUTS = {"product": MultiAnalysis, "copy": MultiCopy, "visual": MultiVisualOptions}


class DesignSpec(Contract):
    brief: Brief
    facts: ProductFacts | list[ProductFacts]
    product: ProductAnalysis | MultiAnalysis
    market: MarketAnalysis
    direction: Direction
    copy_design: CopyDesign | MultiCopy = Field(alias="copy")
    visual: VisualDesign | MultiVisual

    @property
    def items(self):
        return self.facts if isinstance(self.facts, list) else [self.facts]

    @model_validator(mode="after")
    def check_items(self):
        ids = {p.product_id for p in self.items}
        if len(self.items) != len(ids) or len(ids) != len(self.brief.selection):
            raise ValueError("商品数量不符或存在重复商品")
        for part in (self.product, self.copy_design, self.visual):
            expected = ids if len(ids) > 1 else set()
            if set(getattr(part, "products", {})) != expected:
                raise ValueError("商品级槽位与所选商品不一致")
        return self


class CopyPatch(Contract):
    headline: Text | None = None
    subheading: Text | None = None
    cta: Text | None = None


class VisualPatch(Contract):
    palette: Text | None = None
    composition: Text | None = None
    lighting: Text | None = None
    price_emphasis: Literal["normal", "large"] | None = None


PATCHES = {"copy": CopyPatch, "visual": VisualPatch}


class ItemVisualPatch(Contract):
    size: Literal["normal", "large", "small"] | None = None
    position: Text | None = None


class MultiCopyPatch(CopyPatch):
    products: dict[Text, ItemCopy] | None = None


class MultiVisualPatch(VisualPatch):
    layout: Layout | None = None
    products: dict[Text, ItemVisualPatch] | None = None


MULTI_PATCHES = {"copy": MultiCopyPatch, "visual": MultiVisualPatch}


class PatchIssue(Contract):
    agent: Worker
    field: Text
    reason: Text

    @model_validator(mode="after")
    def valid_target(self):
        path = self.field.split(".")
        item = ItemCopy if self.agent == "copy" else ItemVisual
        nested = (len(path) == 3 and path[0] == "products" and path[1]
                  and path[2] in item.model_fields)
        if not nested and self.field not in PATCHES[self.agent].model_fields and not (
                self.agent == "visual" and self.field == "layout"):
            raise ValueError("审核意见必须指向该角色可修改的字段")
        return self


class PatchReview(Contract):
    passed: StrictBool
    issues: list[PatchIssue] = Field(max_length=12)
    clarification: str = ""

    @model_validator(mode="after")
    def valid_decision(self):
        if sum((self.passed, bool(self.issues), bool(self.clarification))) != 1:
            raise ValueError("审核只能选择通过、指出需重试的字段或要求用户澄清")
        return self


class Review(Contract):
    status: Literal["passed", "failed", "unverified"]
    feedback: str = ""

    @model_validator(mode="after")
    def failure_has_reason(self):
        if self.status == "failed" and not self.feedback.strip():
            raise ValueError("A failed review needs actionable feedback.")
        return self
