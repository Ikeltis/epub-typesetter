<script setup>
import { ref, onMounted, onUnmounted, computed } from 'vue'
import BookList from './views/BookList.vue'
import BookDetail from './views/BookDetail.vue'
import SettingsView from './views/SettingsView.vue'
import ReaderView from './views/ReaderView.vue'

// 极简 hash 路由：#/ 列表，#/book/<id>[/<标签页>] 详情，#/read[/<id>] 独立阅读器
const hash = ref(location.hash)
const onHash = () => { hash.value = location.hash }
onMounted(() => window.addEventListener('hashchange', onHash))
onUnmounted(() => window.removeEventListener('hashchange', onHash))
const route = computed(() => hash.value.match(/^#\/book\/([0-9a-f]{12})(?:\/([a-z]+))?$/) || [])
const bookId = computed(() => route.value[1])
const bookTab = computed(() => route.value[2] || '')
const readMatch = computed(() => hash.value.match(/^#\/read(?:\/([0-9a-f]{12}))?$/))
const isSettings = computed(() => hash.value === '#/settings')
const section = computed(() => (isSettings.value ? 'settings' : readMatch.value ? 'read' : 'books'))
</script>

<template>
  <a href="#main" class="skip-link" @click.prevent="$refs.main.focus()">跳到主要内容</a>
  <header class="topbar">
    <a href="#/" class="brand" title="缮本：修书，修出一个好本子">
      <span class="seal" aria-hidden="true">缮</span><span class="brand-name">缮本</span>
    </a>
    <span class="tagline">把已有的 EPUB 修成规范、好读的 EPUB&nbsp;3</span>
    <nav class="topnav" aria-label="主导航">
      <a href="#/" :aria-current="section === 'books' ? 'page' : undefined">书库</a>
      <a href="#/read" :aria-current="section === 'read' ? 'page' : undefined">阅读器</a>
      <a href="#/settings" :aria-current="section === 'settings' ? 'page' : undefined">大模型设置</a>
    </nav>
  </header>
  <main id="main" ref="main" tabindex="-1" class="container" :class="{ wide: (bookId || readMatch) && !isSettings }">
    <SettingsView v-if="isSettings" />
    <ReaderView v-else-if="readMatch" :rid="readMatch[1] || ''" />
    <BookDetail v-else-if="bookId" :id="bookId" :key="bookId" :initial-tab="bookTab" />
    <BookList v-else />
  </main>
</template>

<style>
main:focus { outline: none; }
</style>
