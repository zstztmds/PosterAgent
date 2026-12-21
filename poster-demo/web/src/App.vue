<script setup>
import { ref, onMounted, onUnmounted, defineAsyncComponent } from 'vue'
import Studio from './Studio.vue'
const Developer = defineAsyncComponent(() => import('./Developer.vue'))
const isDeveloper = ref(false)
const visited = ref(false)
function navigate() {
  isDeveloper.value = location.hash === '#developer'
  if (isDeveloper.value) {
    visited.value = true
    document.body.classList.remove('focus')
  }
  document.title = (isDeveloper.value ? '开发者中心' : '工作台') + ' · 海报工坊'
}
onMounted(() => {
  navigate()
  window.addEventListener('hashchange', navigate)
})
onUnmounted(() => window.removeEventListener('hashchange', navigate))
</script>
<template>
  <div v-show="!isDeveloper"><Studio /></div>
  <div v-if="visited" v-show="isDeveloper"><Developer /></div>
</template>
