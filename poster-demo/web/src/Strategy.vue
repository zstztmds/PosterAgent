<script setup>
import { computed, onMounted, ref } from 'vue'
import { mall } from './mall.js'

const scenes = {
  'promotion.cover':'促销', 'holiday.cover':'节日', 'launch.cover':'新品',
  'brand.cover':'品牌', 'recommendation.cover':'橱窗推荐', common:'通用规则', tools:'校验与评测'
}
const labels = {
  ip_requirement:'IP 出镜要求', ip_visual:'IP 视觉指引', ip_review:'IP 总监审核',
  image_base:'图集 · 生图基础要求', image_cover:'图集 · 封面', image_ip:'图集 · 主体造型',
  image_detail:'图集 · 详情', image_edit:'图集 · 修改', edit_scope:'修图范围',
  selling_rule:'卖点使用', worker_rules:'子 Agent 通用要求', detail_skill:'详情 Skill',
  'shared-scene':'单图 · 多商品 Skill', '05-poster-banner':'单图 · 促销 Skill',
  single_base:'单图 · 生图基础要求', single_scene:'单图 · 场景构图', single_grid:'单图 · 分栏',
  single_price:'单图 · 价格', single_uniform:'单图 · 平级展示', single_feature:'单图 · 主推',
  single_showcase:'单图 · 橱窗', single_snack:'单图 · 零食', single_edit:'单图 · 修改', single_multi:'单图 · 多商品',
  ip_check:'个人 IP 入库校验', eval_single:'封面评分（含盲评）', eval_pair:'A/B 盲评补充',
  cover_skill:'封面 Skill', planning:'需求解析', product:'商品分析', market:'市场分析', copy:'文案设计',
  visual:'视觉设计', art_review:'艺术总监审核', quality:'成图质检', patch_review:'修图审核',
  patch_copy:'修图文案', patch_visual:'修图视觉', task_product:'商品任务', task_market:'市场任务',
  task_copy:'文案任务', task_visual:'视觉任务'
}
const scene = ref('promotion.cover'), version = ref(''), policy = ref(null), draft = ref({})
const field = ref('cover_skill'), busy = ref(false), message = ref(''), error = ref('')
const fields = computed(() => Object.keys(labels).filter(k => Object.hasOwn(draft.value, k)))
const loginUrl = new URL('/admin/login', location.origin)
loginUrl.port = '3003'
const changes = computed(() => Object.fromEntries(Object.entries(draft.value).filter(([k,v]) => v !== policy.value?.prompts[k])))
const modified = computed(() => Object.keys(changes.value).length)
async function run(call, notice) {
  if (busy.value) return
  busy.value = true
  error.value = message.value = ''
  try {
    const next = await call()
    policy.value = next
    version.value = next.version
    scene.value = next.scene
    draft.value = { ...next.prompts }
    if (!fields.value.includes(field.value)) field.value = fields.value[0]
    message.value = notice
  } catch (e) { error.value = e.message }
  finally { busy.value = false }
}
function read(nextScene, n) {
  if (modified.value && !confirm('切换后会丢弃未保存的修改，确定继续吗？')) return
  run(() => mall('/admin/poster/scenes/' + nextScene + (n ? '?version=' + n : '')), '')
}
function save() {
  run(() => mall('/admin/poster/strategies', { method: 'POST', body: {
    scene: scene.value, baseVersion: policy.value.version, changes: changes.value
  }}), '新版本已保存，线上策略未变。')
}
function publish() {
  const {version, revision, activeVersion} = policy.value
  if (!confirm('将' + scenes[scene.value] + '从 v' + activeVersion +
    ' 切换到 v' + version + '？仅影响之后的新任务。')) return
  run(() => mall('/admin/poster/scenes/' + scene.value + '/active', {
    method: 'PUT', body: { version, revision }
  }), '已切换生效版本。')
}
onMounted(() => read(scene.value))
</script>
<template>
  <div class="card strategy">
    <div class="row">
      <div class="segment" style="flex-wrap:wrap">
        <button v-for="(name,id) in scenes"
          :key="id" :aria-pressed="scene===id" :disabled="busy" @click="read(id)">{{name}}</button>
      </div>
      <form @submit.prevent="read(scene, version)">
        <label>版本 <input type="number" required min="1" v-model.number="version" :disabled="busy"></label>
        <button class="link" :disabled="busy">查看</button>
        <button type="button" class="link" :disabled="busy" @click="read(scene)">读取生效版</button>
      </form>
    </div>
    <p v-if="error" class="failure" role="alert">{{ error }}</p>
    <p v-if="busy" role="status">正在连接商城…</p>
    <template v-if="policy">
      <p v-if="scene==='common'">适用于所有活动。IP 出镜要求会同时传给视觉设计、总监审核和封面生图。</p>
      <p v-else-if="scene==='tools'">校验在保存 IP 时执行。封面评分和 A/B 盲评共用评分标准。</p>
      <p v-else>适用于{{ scenes[scene] }}的封面、图集、单图和修图。人物露脸和生图要求请在「通用规则」中修改。</p>
      <div class="row">
        <select v-model="field" aria-label="提示词类型">
          <option v-for="id in fields" :key="id" :value="id">{{ labels[id] }}{{ id in changes ? ' *' : '' }}</option>
        </select>
        <small>查看 v{{ policy.version }}　当前生效 v{{ policy.activeVersion }}</small>
      </div>
      <textarea v-model="draft[field]" :aria-label="labels[field]" :disabled="busy" maxlength="8000" spellcheck="false" />
      <small><span v-if="scene!=='tools'">可用变量 <code>${poster_type}</code> 和 <code>${product_count}</code>。</span>保存会创建独立版本，选择旧版本并设为生效即可回滚。</small>
      <p v-if="message" role="status">{{ message }}</p>
      <div class="row">
        <button class="link" :disabled="busy || !!modified || policy.version===policy.activeVersion" @click="publish">设为生效版本</button>
        <button class="primary" :disabled="busy || !modified || Object.values(changes).some(v=>!v.trim())" @click="save">保存为新版本</button>
      </div>
    </template>
    <p v-else-if="!busy">请用管理员账号<a :href="loginUrl.href" class="link" target="_blank" rel="noopener">登录商城</a>，然后点击「读取生效版」。</p>
  </div>
</template>
