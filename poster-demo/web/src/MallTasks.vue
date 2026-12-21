<script setup>
import { ref } from 'vue'
import { mallTask } from './mall.js'

const panel = ref(null), entries = ref([]), message = ref(''), cover = ref(''), retry = ref('')
let view = 0
const label = t => (t.scene === 'holiday.cover' ? '节日' : '促销') + ' · v' + t.strategy_version +
  ' · Skill ' + (t.skill_applied ? '已启用' : '已关闭')
function reset() {
  if (cover.value) URL.revokeObjectURL(cover.value)
  cover.value = retry.value = message.value = ''
  entries.value = []
  return ++view
}
async function show(load) {
  const current = reset()
  if (!panel.value.open) panel.value.showModal()
  message.value = '正在读取商城任务…'
  try {
    let task = await load()
    if (current !== view) return
    if (Array.isArray(task)) {
      entries.value = task
      message.value = task.length ? '选择任务查看封面和进度' : '当前账号还没有商城任务'
      return
    }
    while (['PENDING', 'RUNNING'].includes(task.status)) {
      message.value = label(task) + ' · ' + task.stage + '。关闭窗口后任务会继续运行。'
      await new Promise(resolve => setTimeout(resolve, 1500))
      if (current !== view) return
      task = await mallTask('/' + task.id)
      if (current !== view) return
    }
    message.value = label(task) + ' · ' + (task.error || task.stage) +
      (task.retries ? ' · 已重试 ' + task.retries + ' 次' : '')
    if (task.status === 'SUCCEEDED') {
      const blob = await mallTask('/' + task.id + '/cover')
      if (current !== view) return
      if (blob) cover.value = URL.createObjectURL(blob)
      else message.value += '。模拟模式只记录提示词。'
    } else if (['FAILED', 'INTERRUPTED'].includes(task.status)) retry.value = task.id
  } catch (error) {
    if (current === view) message.value = error.message + ' 如已提交，请先查看任务记录。'
  }
}
async function submit(body, force) {
  const raw = new TextEncoder().encode(JSON.stringify([body, force]))
  const hash = await crypto.subtle.digest('SHA-256', raw)
  const slot = 'mall:pending:' + Array.from(new Uint8Array(hash)).join('-')
  const key = sessionStorage.getItem(slot) || crypto.randomUUID()
  sessionStorage.setItem(slot, key)
  await show(async () => {
    const task = await mallTask(force ? '?force=true' : '', body, key)
    sessionStorage.removeItem(slot)
    return task
  })
}
function resume(id) { show(() => mallTask('/' + id + '/resume', {})) }
defineExpose({submit, history: () => show(() => mallTask())})
</script>
<template>
  <dialog id="mallPanel" ref="panel" @close="reset">
    <button class="close icon" aria-label="关闭" @click="panel.close()">×</button>
    <h2>商城封面</h2>
    <p role="status">{{ message }}</p>
    <img v-if="cover" id="mallCover" :src="cover" alt="商城任务封面">
    <div id="mallItems">
      <button v-for="item in entries" :key="item.id" @click="show(() => mallTask('/' + item.id))">
        {{ label(item) }} · {{ item.stage }} · {{ item.updated_at }}
      </button>
      <button v-if="retry" @click="resume(retry)">按原策略续跑</button>
    </div>
  </dialog>
</template>
