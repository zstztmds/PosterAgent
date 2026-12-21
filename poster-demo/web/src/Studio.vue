<script setup>
import { ref, onMounted } from 'vue'
import MallTasks from './MallTasks.vue'
import { mountStudio } from './studio.js'
const tasks = ref(null)
onMounted(() => mountStudio(tasks.value))
</script>
<template>
<header class="appbar">
<a class="brand" href="?shop=seafood" id="home">
<span class="logo" aria-hidden="true"></span>海报工坊</a>
<nav id="tabs" hidden>
<button class="active" id="workspace"><i data-i="grid"></i>工作台</button>
<button data-open="recent" aria-label="我的作品"><i data-i="folder"></i>我的作品</button>
<button data-open="library"><i data-i="user"></i>个人 IP</button>
</nav>
<div class="spacer"></div>
<a id="evalLink" hidden href="#developer" title="开发者中心" aria-label="开发者中心"><i data-i="metrics"></i><span>开发者中心</span></a>
<button class="icon" title="使用帮助" aria-label="使用帮助" data-open="help"><i data-i="help"></i></button>
<button class="icon" title="模型与数据源" aria-label="模型与数据源" data-open="settings"><i data-i="settings"></i></button>
<label id="shopLabel" hidden><i data-i="shop"></i><select id="shop" aria-label="切换店铺"></select></label>
<button id="showcaseLabel" data-open="settings" hidden></button>
</header>
<section id="connect" hidden>
<div><span class="eyebrow">抖音达人橱窗</span>
<h2>从橱窗选品，制作带货海报</h2>
<p>授权后读取商品标题、主图和售价。选 1–18 款商品，制作活动封面与商品详情页。</p>
<div id="authMessage" role="alert"></div>
<a class="linkButton" id="authorize" href="/douyin/authorize" hidden>授权抖音橱窗</a>
<details id="setup" hidden><summary>如何配置应用授权</summary>
<p>应用运营者在服务端 .env 设置 DOUYIN_CLIENT_KEY、DOUYIN_CLIENT_SECRET 和 DOUYIN_REDIRECT_URI，申请 alliance.kol.store_manage 权限。回调路径为 /douyin/callback。重启后使用登记的 HTTPS 域名访问。</p>
</details>
<small>已接入的达人只需扫码授权。工作台不会修改或上架商品。</small>
</div>
<div class="trial"><b>先用示例橱窗试选商品</b>
<div id="sampleStrip"></div>
<a class="linkButton" href="?shop=showcase-demo">体验示例橱窗</a>
<small>使用本地零食样例，不读取抖音账号。</small>
<div id="mallEntry" hidden><b>直接进入商城店铺</b><nav id="mallLinks" aria-label="商城店铺"></nav></div>
</div></section>

<div id="mobile" hidden><button data-pane="setup">创作设置</button><button data-pane="canvas">画布预览</button></div>
<main id="right" hidden>
<aside id="left" hidden>
<form id="brief">
<div class="fields">
<div class="row intro"><h1 id="requirements">创作设置</h1><button type="button" id="reset" class="muted"><i data-i="reset"></i>重置</button></div>
<fieldset><legend>活动类型</legend>
<select id="type" hidden><option value="promotion">促销</option><option value="launch">新品</option><option value="brand">品牌</option><option value="holiday">节日</option></select>
<div id="types" class="options"></div>
<div id="slots"></div></fieldset>
<fieldset id="mallPilot" hidden>
<div class="row"><button type="button" id="mallSubmit" class="link" @click="$refs.queueSubmit.click()">提交商城封面任务</button>
<button id="mallHistory" type="button" class="link" @click="tasks.history()">任务记录</button></div>
<small>仅限授权商城账号，使用商品原图。普通生成也自动使用已发布策略。</small>
</fieldset>
<fieldset><legend>生成内容</legend>
<select id="output" hidden><option value="album">整套图集</option><option value="cover">仅封面</option></select>
<div id="outputs" class="options"></div></fieldset>
<fieldset>
<div class="row"><b>选择商品 <span id="counter"></span></b><button type="button" id="all" class="link">全选</button></div>
<div id="choices"></div><button type="button" id="more" hidden>加载更多商品</button>
<div class="row productLinks"><button type="button" data-open="selected" id="checkList"><i data-i="list"></i>查看选品</button>
<button type="button" id="replace" data-open="files"><i data-i="upload"></i><span id="uploadText">替换商品图</span></button></div>
</fieldset>
<fieldset><div class="row"><label for="ipChoice">封面个人 IP <em>选填</em></label>
<button type="button" class="link" data-open="library"><i data-i="plus"></i>管理 IP</button></div>
<select id="ipChoice"><option value="">不使用个人 IP</option></select>
<small id="ipSummary"></small></fieldset>
<fieldset><label for="preference">个性化要求 <em>选填</em></label>
<div class="message"><textarea id="preference" maxlength="1000" placeholder="描述想突出的卖点、文案或画面风格…"></textarea><span id="count"></span></div></fieldset>
<div id="skillChoice" hidden><label class="row"><span><i data-i="spark"></i><span id="skillLabel">图集视觉 Skill</span></span><input type="checkbox" role="switch" id="useSkills" autocomplete="off"></label>
<small id="ruleHint"></small></div>
</div>
<footer>
<div id="submitControls"><button class="primary" id="generate"><i data-i="spark"></i><span id="generateText">生成图集</span></button>
<button hidden type="submit" ref="queueSubmit" id="queueSubmit"></button>
<div class="generation-options"><small id="cost"></small><button id="regenerate" type="submit" title="即使已有相同作品，也重新生成一份">重新生成</button></div></div>
<div id="taskProgress" hidden>
  <div class="row"><b id="taskStage"></b><time id="taskTime"></time></div>
  <button type="button" class="link" data-background hidden>转到后台，继续创作</button>
</div>
</footer>
</form>
</aside>
<section id="canvas">
<div class="tools row">
<div class="cluster"><h2>画布预览</h2><span id="badge">排版示例</span><select aria-label="查看版本" id="version" hidden></select></div>
<div class="cluster zoom">
<button id="minus" title="缩小" aria-label="缩小"><i data-i="minus"></i></button>
<button id="scale" title="恢复适应窗口">100%</button>
<button id="plus" title="放大" aria-label="放大"><i data-i="plus"></i></button>
<button id="expand" title="切换专注预览" aria-label="切换专注预览"><i data-i="expand"></i></button>
</div>
</div>
<div id="stage">
<div id="scroll">
<div id="paper">
<div id="draft"></div>
<img id="pageImg" hidden alt="当前页面"><img id="image" hidden alt="本轮生成的海报">
</div></div>
<button id="prev" aria-label="上一页"><i data-i="arrow"></i></button>
<button id="next" aria-label="下一页"><i data-i="arrow"></i></button>
<div id="working" hidden><span></span><strong role="status">正在生成</strong><small>完成后将在这里展示作品</small>
<time id="elapsed"></time><button class="link" type="button" data-background hidden>转到后台</button></div>
</div>
<div class="strip"><div id="film"></div></div>
<div id="actions" hidden>
<button data-open="logs"><i data-i="list"></i>创作记录</button>
<button data-open="editPanel" id="change"><i data-i="pen"></i>修改海报</button>
<a id="download" hidden><i data-i="download"></i>下载本页</a>
</div>
<select hidden id="pagePicker" aria-label="查看或修改页面"></select>
</section>
</main>
<output id="status" role="status">正在读取商品…</output>
<MallTasks ref="tasks" />
<dialog id="library"><h2>管理个人 IP</h2>
<small>人物 IP 请上传同一个人的单人照，正脸或侧脸清晰可见。创作时参考照片会发送给生图服务。</small>
<label>名称<input type="text" maxlength="60" id="ipName" placeholder="给这个形象起个名字"></label>
<label>形象类型<select id="ipKind"><option>人物</option><option>宠物</option><option>虚拟形象</option><option>其他</option></select></label>
<label>介绍<textarea id="ipIntro" maxlength="1000" placeholder="主体是谁，有哪些辨识特征"></textarea></label>
<div id="photos"></div>
<label>添加照片<input type="file" id="ipFiles" accept="image/png,image/webp,image/jpeg" multiple></label>
<small id="ipCheckHint"></small>
<button type="button" id="ipSave">保存并选用</button><button type="button" id="ipNew" class="secondary">新建</button><button type="button" id="ipDelete" class="secondary" hidden>删除</button>
<small id="ipError" role="status"></small>
</dialog>
<dialog id="files"><h2>替换商品图</h2>
<label id="uploadLabel" hidden>商品原图<input id="upload" type="file" multiple accept="image/png,image/jpeg,image/webp">
<small id="uploadHelp">如需替换，请按所选商品的列表顺序上传，每款一张。</small></label>

<div class="row"><button id="clearFiles">恢复默认</button><button data-close class="primary">完成</button></div></dialog>
<dialog id="selected"><h2>已选商品</h2><small id="layoutHint"></small><div id="basket"></div></dialog>
<dialog id="editPanel"><h2>修改当前版本</h2><form id="edit">
<label>意见来源<select id="source"><option value="user">用户意见</option><option value="reflection">Reflection 反馈</option></select></label>
<small id="editHint"></small>
<label>修改意见<textarea required maxlength="1000" id="feedback" placeholder="例如：首图换深蓝，第二张虾仁放大"></textarea></label><button class="primary">提交修改</button></form></dialog>
<dialog id="logs">
<h2>创作记录</h2>
<section id="album" hidden><b id="albumInfo"></b><small id="albumReview"></small></section>
<section id="pair" hidden>
<h2>首版海报对照</h2>
<p>复用首版商品原图、分析和文案，由视觉 Agent 重新提案，艺术总监选出一套生图。左侧新需求不影响本次对照。</p>
<div id="pairGrid"></div>
<small>对比时看文字是否清晰、每个价签是否对应商品、包装是否完整。生图存在随机性。</small>
</section>

<section id="art" hidden><h2>艺术总监选稿</h2><p id="decision"></p><div id="concepts"></div></section>

<section id="run" hidden><small id="policyVersions" hidden></small><h3>执行步骤</h3><ol id="steps"></ol><details><summary>设计稿</summary><pre id="spec"></pre></details>
<details><summary>完整调用记录和图像提示词</summary><pre id="trace"></pre></details><p id="review"></p></section></dialog>
<dialog id="recent"><h2>我的作品</h2><small>当前店铺的近期任务和作品。续跑沿用提交时的商品信息和价格。</small><div id="taskList"></div><div id="historyList"></div><button id="newProject" class="primary"><i data-i="plus"></i>新建作品</button></dialog>
<dialog id="settings"><h2>模型与数据源</h2><p id="mode"></p>
<div id="sourceNav" hidden><strong id="sourceName"></strong>
<a href="?shop=douyin" id="backToDouyin">抖音橱窗</a><a href="?shop=digital" id="backToMall">原商城</a>
<a href="/douyin/authorize" id="reauth" hidden>重新授权</a>
<form method="post" action="/douyin/disconnect" id="disconnect" hidden><button>断开连接</button></form>
</div>

</dialog>
<dialog id="help"><h2>使用帮助</h2>
<h3>01　选择商品</h3><p>切换店铺和活动类型，勾选商品。可在「查看选品」核对规格、价格和活动时间。</p>
<h3>02　设计封面</h3><p>选用个人 IP，或直接写下卖点、标题和风格。排版示例仅展示封面与详情的结构，实际创意、商品分组及页数由 Agent 设计。</p>
<h3>03　生成与调整</h3><p>生成前请留意按钮下的计费说明。完成后切换缩略图查看各页，支持按页修改、下载和查看创作记录。发布前请核对文字和价格。</p></dialog>
</template>
