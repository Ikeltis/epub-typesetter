<script setup>
// 独立阅读器：直接打开任意一本 EPUB 看——不建项目、不体检、不修改。打开过的书留在列表里，下次直接点开。
import { ref, onMounted } from 'vue'
import { api } from '../api.js'
import PreviewPanel from '../components/PreviewPanel.vue'
import { size } from '../format.js'

const props = defineProps({ rid: { type: String, default: '' } })

const books = ref([])
const error = ref('')
const opening = ref(false)
const dragging = ref(false)

async function load() {
  try { books.value = await api.readerBooks(); error.value = '' } catch (e) { error.value = `加载失败：${e.message}` }
}

async function openFiles(files) {
  const f = [...files].find((x) => x.name.toLowerCase().endsWith('.epub'))
  if (!f) { error.value = '请选择 .epub 文件'; return }
  opening.value = true
  try {
    const m = await api.readerOpen(f)
    location.hash = `#/read/${m.id}`
    await load()
  } catch (e) { error.value = `打开失败：${e.message}` }
  opening.value = false
}

async function remove(b) {
  if (!confirm(`从阅读器里移除《${b.filename}》？（只删阅读器里的这份副本，不影响你电脑上的文件和「我的书」）`)) return
  try {
    await api.readerRemove(b.id)
    if (props.rid === b.id) location.hash = '#/read'
    await load()
  } catch (e) { error.value = `移除失败：${e.message}` }
}

function onDrop(e) { dragging.value = false; openFiles(e.dataTransfer.files) }
function onLeave(e) { if (!e.currentTarget.contains(e.relatedTarget)) dragging.value = false }
const current = () => books.value.find((b) => b.id === props.rid)

onMounted(load)
</script>

<template>
  <div class="reader">
    <aside class="sheet shelf dropzone" :class="{ dragging }" aria-labelledby="shelf-title"
           @dragover.prevent="dragging = true" @dragleave="onLeave" @drop.prevent="onDrop">
      <h1 id="shelf-title" class="page-title">阅读器</h1>
      <p class="muted small">直接打开一本 EPUB 来看，不体检、不改动。也可以把文件拖到这里。</p>
      <label class="btn primary open-btn" :class="{ disabled: opening }">
        <input type="file" class="sr-only" accept=".epub" :disabled="opening"
               @change="openFiles($event.target.files); $event.target.value = ''" />
        <span v-if="opening" class="spinner" aria-hidden="true"></span>{{ opening ? '正在打开…' : '打开 EPUB' }}</label>
      <p v-if="error" class="notice error small" role="alert">{{ error }}</p>
      <nav v-if="books.length" aria-label="打开过的书">
        <ul class="list">
          <li v-for="b in books" :key="b.id" :class="{ on: b.id === rid }">
            <a :href="`#/read/${b.id}`" :title="b.filename" :aria-current="b.id === rid ? 'page' : undefined">{{ b.filename }}</a>
            <span class="muted small num">{{ size(b.size) }}</span>
            <button class="quiet icon-btn sm remove" :aria-label="`从阅读器移除《${b.filename}》`" title="从阅读器移除" @click="remove(b)">
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg></button>
          </li>
        </ul>
      </nav>
      <p v-else class="muted small">还没有打开过书。</p>
    </aside>
    <section class="sheet view" :aria-label="current()?.filename || '阅读'">
      <template v-if="rid">
        <h2 class="title">{{ current()?.filename || '' }}</h2>
        <PreviewPanel :key="rid" :rid="rid" />
      </template>
      <div v-else class="empty">
        <p>打开一本 EPUB，或从左边挑一本看过的。</p>
      </div>
    </section>
  </div>
</template>

<style scoped>
.reader { display: grid; grid-template-columns: 280px minmax(0, 1fr); gap: 28px; align-items: start; }
.shelf, .view { padding: 20px 22px; }
.shelf { border-style: dashed; }
@media (max-width: 800px) { .reader { grid-template-columns: 1fr; padding-top: 0; } }
.shelf { position: sticky; top: 16px; }
@media (max-width: 800px) { .shelf { position: static; } }
.open-btn { width: 100%; cursor: pointer; }
.open-btn:focus-within { box-shadow: var(--ring); }
.open-btn.disabled { opacity: .6; pointer-events: none; }
.view .title { font-family: var(--serif); font-size: var(--t1); margin: 0 0 10px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.list { list-style: none; padding: 0; margin: 14px -8px 0; }
.list li { display: flex; align-items: center; gap: 6px; padding: 4px 4px 4px 10px; border-radius: var(--r); }
.list li:hover { background: var(--sheet-2); }
.list li.on { background: var(--cover-wash); }
.list li a { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--ink); text-decoration: none; font-size: 14px; }
.list li.on a { font-weight: 600; color: var(--cover); }
.list li a:hover { text-decoration: underline; }
.remove { color: var(--ink-3); }
.remove:hover:not(:disabled) { color: var(--zhu); }
</style>
