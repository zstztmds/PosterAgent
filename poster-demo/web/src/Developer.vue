<script setup>
import { computed, ref, onMounted } from 'vue'
import Strategy from './Strategy.vue'
import { standalone } from './mall.js'

const tab = ref('samples'), group = ref('全部'), rows = ref([]), error = ref('')
const groups = computed(() => ['全部', ...new Set(rows.value.map(r => r.group))])
const shown = computed(() => rows.value.filter(r => group.value === '全部' || r.group === group.value))
const selected = ref(null)
const current = computed(() => shown.value.find(r => r.id === selected.value) || shown.value[0])
async function load() {
  error.value = ''
  try {
    const res = await fetch('/dev/eval/examples')
    if (!res.ok) throw Error()
    rows.value = await res.json()
  } catch {
    error.value = '测试集读取失败，请确认本机已启动新版 Python 服务。'
  }
}
onMounted(load)
</script>
<template>
  <section class="dev">
    <header class="appbar">
      <a class="brand" href="#"><span class="logo"></span>海报工坊</a>
      <span class="divider">开发者中心</span>
      <div class="spacer"></div>
      <a class="link" href="#">返回工作台</a>
    </header>
    <div class="dev-body">
      <div class="dev-title">
        <h1>{{ tab === 'samples' ? '测试数据集' : '策略管理' }}</h1>
        <nav class="segment">
          <button :aria-pressed="tab==='samples'" @click="tab='samples'">数据集</button>
          <button :aria-pressed="tab==='strategy'" @click="tab='strategy'">策略管理</button>
          <a href="/dev/eval" target="_blank" rel="noopener">封面评测 ↗</a>
        </nav>
      </div>
      <section v-show="tab==='samples'">
        <div class="filters">
          <button v-for="g in groups" :key="g" :aria-pressed="g===group" @click="group=g">{{ g }}</button>
          <div class="spacer"></div><small>{{ shown.length }} 条样本</small>
        </div>
        <div v-if="error" class="card failure">{{ error }} <button class="link" @click="load">重试</button></div>
        <div v-else-if="current" class="dev-grid">
          <div class="card examples">
            <button v-for="item in shown" :key="item.id" :aria-pressed="item===current" @click="selected=item.id">
              <b>{{ item.id }}</b><span>{{ item.question }}<small>{{ item.products.join(' · ') }}</small></span>
            </button>
          </div>
          <div class="card exhibit">
            <div class="row"><h2>{{ current.id }} · {{ current.group }}</h2><small>{{ current.has_cover ? '历史样图' : '需求样本' }}</small></div>
            <img v-if="current.has_cover" :key="current.id" :src="'/dev/eval/examples/'+current.id+'/cover'" alt="该样本暂无历史封面">
            <p>{{ current.question }}</p>
            <a class="primary" :href="'?shop=market&example='+current.id" target="_blank" rel="noopener">在工作台打开需求 ↗</a>
            <small>按当前商城选品预填，不会自动生图。</small>
          </div>
        </div>
        <p v-else>正在载入样本…</p>
      </section>
      <template v-if="!standalone">
        <KeepAlive><Strategy v-if="tab==='strategy'" /></KeepAlive>
      </template>
      <p v-else-if="tab==='strategy'">独立模式下请从 <a class="link" href="http://127.0.0.1:5186/#developer">完整工作台</a> 管理策略。</p>
    </div>
  </section>
</template>
