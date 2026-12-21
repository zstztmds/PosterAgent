# Ecom Details 视觉规则

多商品首轮默认使用本项目的[场景合影 Skill](shared-scene/SKILL.md)，只注入视觉子 Agent。由它构思一张共同场景，单独处理主推关系。下表保留启用的模板来源。

| 来源 | 适用条件 | 保留和适配 |
|---|---|---|
| [05 促销海报](https://github.com/liangdabiao/ecom-details-image/blob/main/references/templates/05-poster-banner.json) | 单品促销，手动开启 | 放大活动价、弱化原价，统一金额格式。 |

两条规则只指导首轮视觉构图。显式的商家要求、商品事实和单品大小位置优先。非促销场景不要求添加价格。修图沿用已确认的设计稿，避免重复注入。
