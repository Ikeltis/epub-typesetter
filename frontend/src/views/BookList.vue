<script setup>
import { ref, computed, onMounted, onUnmounted } from 'vue'
import { api, BUSY, UPLOAD_EXTS } from '../api.js'
import StatusBadge from '../components/StatusBadge.vue'
import { size, dateTime, isoTime, count } from '../format.js'

const books = ref([])
const error = ref('')
const uploading = ref(false)
const dragging = ref(false)
let timer

async function load() {
  try {
    books.value = await api.books()
    error.value = ''
  } catch (e) { error.value = `加载失败：${e.message}` }
  clearTimeout(timer)
  if (books.value.some((b) => BUSY.has(b.status))) timer = setTimeout(load, 1500)
}

async function upload(files) {
  const list = [...files].filter((f) => UPLOAD_EXTS.some((x) => f.name.toLowerCase().endsWith(x)))
  if (!list.length) { error.value = '请选择 EPUB、TXT，或 Kindle 的 MOBI、AZW、AZW3 文件'; return }
  uploading.value = true
  try {
    let last
    for (const f of list) last = await api.upload(f)
    if (list.length === 1) location.hash = `#/book/${last.id}`
    else await load()
  } catch (e) { error.value = `上传失败：${e.message}` }
  uploading.value = false
}

function onDrop(e) { dragging.value = false; upload(e.dataTransfer.files) }
// 拖动经过子元素时会先触发 dragleave：只在真正离开拖放区时取消高亮
function onLeave(e) { if (!e.currentTarget.contains(e.relatedTarget)) dragging.value = false }
const open = (id) => { location.hash = `#/book/${id}` }

// ---- 删除：单本或多选（正在处理的书不能删，后端也会拒绝） ----
const selected = ref(new Set())
const deleting = ref(false)
const busy = (b) => BUSY.has(b.status)
const deletable = computed(() => books.value.filter((b) => !busy(b)))
const picked = computed(() => books.value.filter((b) => selected.value.has(b.id)))
const allPicked = computed(() => deletable.value.length > 0 && deletable.value.every((b) => selected.value.has(b.id)))
const totalSize = computed(() => books.value.reduce((n, b) => n + (b.size || 0), 0))
const pickedSize = computed(() => picked.value.reduce((n, b) => n + (b.size || 0), 0))
const bookName = (b) => b.title || b.filename || b.id
function toggle(b, on) {
  const s = new Set(selected.value)
  if (on) s.add(b.id); else s.delete(b.id)
  selected.value = s
}
function toggleAll(on) { selected.value = new Set(on ? deletable.value.map((b) => b.id) : []) }
async function removeBooks(list) {
  list = list.filter((b) => !busy(b))
  if (!list.length || deleting.value) return
  const names = list.slice(0, 10).map((b) => `《${bookName(b)}》`).join('\n')
  const more = list.length > 10 ? `\n……等共 ${list.length} 本` : ''
  if (!confirm(`删除${list.length === 1 ? '这本书' : `下面 ${list.length} 本书`}的原件和所有处理结果？删除后无法恢复。\n\n${names}${more}`)) return
  deleting.value = true
  const failed = []
  for (const b of list) {
    try { await api.remove(b.id) } catch (e) { failed.push(`《${bookName(b)}》：${e.message}`) }
  }
  deleting.value = false
  const s = new Set(selected.value)
  for (const b of list) s.delete(b.id)
  selected.value = s
  await load()
  if (failed.length) error.value = `有 ${failed.length} 本没删掉：${failed.join('；')}`
}

onMounted(load)
onUnmounted(() => clearTimeout(timer))
</script>

<template>
  <div class="page-head">
    <h1>书库</h1>
    <p class="muted small">上传后自动体检；原件不会被修改，修复结果另存一份。</p>
  </div>

  <section class="dropzone upload" :class="{ dragging }" aria-labelledby="upload-title"
           @dragover.prevent="dragging = true" @dragleave="onLeave" @drop.prevent="onDrop">
    <div class="upload-icon" aria-hidden="true">
      <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M12 15V4m0 0L7.5 8.5M12 4l4.5 4.5"/><path d="M4 15v3a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-3"/></svg>
    </div>
    <div class="upload-text">
      <h2 id="upload-title">把电子书拖到这里</h2>
      <p class="muted small">EPUB、TXT，或 Kindle 的 MOBI、AZW、AZW3（先转成 EPUB；TXT 按「第X章」等写法识别章节；有 DRM 加密的书无法转换）</p>
    </div>
    <label class="btn primary upload-btn" :class="{ disabled: uploading }">
      <input type="file" class="sr-only" :accept="UPLOAD_EXTS.join(',')" multiple
             :disabled="uploading" @change="upload($event.target.files); $event.target.value = ''" />
      <span v-if="uploading" class="spinner" aria-hidden="true"></span>{{ uploading ? '上传中…' : '选择文件' }}
    </label>
  </section>
  <p v-if="error" class="notice error" role="alert">{{ error }}</p>

  <section class="card list" aria-labelledby="list-title">
    <div class="row list-head">
      <h2 id="list-title">我的书</h2>
      <span v-if="books.length" class="muted small num">{{ count(books.length) }} 本 · {{ size(totalSize) }}</span>
      <span class="spacer"></span>
      <div v-if="picked.length" class="row selbar" role="status">
        <span class="small num">已选 {{ picked.length }} 本（{{ size(pickedSize) }}）</span>
        <button class="danger sm" :disabled="deleting" @click="removeBooks(picked)">
          <span v-if="deleting" class="spinner" aria-hidden="true"></span>{{ deleting ? '删除中…' : '删除所选' }}</button>
        <button class="sm" :disabled="deleting" @click="toggleAll(false)">取消选择</button>
      </div>
    </div>
    <div v-if="!books.length" class="empty">
      <p>还没有上传过书。</p>
      <p class="small">把 EPUB 拖到上面的区域，或点「选择文件」。</p>
    </div>
    <div v-else class="table-wrap">
      <table class="books">
        <thead><tr>
          <th class="chk"><input type="checkbox" aria-label="全选（正在处理的书除外）" :checked="allPicked"
                                 :disabled="!deletable.length || deleting" @change="toggleAll($event.target.checked)" /></th>
          <th>书名</th><th class="col-file">文件</th><th>格式</th><th class="num">大小</th><th class="col-date">上传时间</th><th>状态</th>
          <th><span class="sr-only">操作</span></th></tr></thead>
        <tbody>
          <tr v-for="b in books" :key="b.id" class="clickable" :class="{ picked: selected.has(b.id) }" @click="open(b.id)">
            <td class="chk" @click.stop>
              <input type="checkbox" :checked="selected.has(b.id)" :disabled="busy(b) || deleting"
                     :aria-label="busy(b) ? `《${bookName(b)}》正在处理中，不能选` : `选中《${bookName(b)}》`"
                     @change="toggle(b, $event.target.checked)" /></td>
            <td class="title-cell">
              <a :href="`#/book/${b.id}`" class="book-title" @click.stop>{{ b.title || '（未读到书名）' }}</a>
              <div class="muted small">{{ b.author }}</div></td>
            <td class="small muted col-file"><div class="fname" :title="b.filename">{{ b.filename }}</div></td>
            <td class="small nowrap"><span class="mono">EPUB {{ b.version || '?' }}</span>
              <div v-if="b.source_format" class="muted" :title="`由 ${b.source_format.toUpperCase()} 转换`">由 {{ b.source_format.toUpperCase() }} 转换</div></td>
            <td class="num small">{{ size(b.size) }}</td>
            <td class="small muted nowrap col-date num"><time :datetime="isoTime(b.created)">{{ dateTime(b.created) }}</time></td>
            <td><StatusBadge :status="b.status" /></td>
            <td class="ops" @click.stop>
              <button class="link danger" :disabled="busy(b) || deleting"
                      :aria-label="busy(b) ? `《${bookName(b)}》正在处理中，不能删除` : `删除《${bookName(b)}》`"
                      :title="busy(b) ? '正在处理中，不能删除' : '删除这本书'" @click="removeBooks([b])">删除</button></td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>

<style scoped>
.upload { display: flex; align-items: center; gap: 18px; padding: 22px 24px; border-radius: var(--radius); margin-bottom: 20px; }
.upload-icon { flex: none; display: grid; place-items: center; width: 52px; height: 52px; border-radius: 50%;
  background: var(--accent-weak); color: var(--accent); }
.upload-text { flex: 1; min-width: 0; }
.upload-text h2 { margin: 0 0 2px; font-size: 17px; }
.upload-text p { margin: 0; }
.upload-btn { flex: none; cursor: pointer; }
.upload-btn:focus-within { box-shadow: var(--ring); }
.upload-btn.disabled { opacity: .6; pointer-events: none; }
@media (max-width: 640px) {
  .upload { flex-direction: column; text-align: center; }
  .upload-btn { width: 100%; }
}

.list { padding-bottom: 8px; }
.list-head { margin-bottom: 8px; min-height: 34px; }
.list-head h2 { margin: 0; }
.selbar { gap: 8px; }
.books td { vertical-align: middle; }
.chk { width: 1%; padding-right: 0; }
.title-cell { min-width: 13em; }
.book-title { color: var(--text); font-weight: 600; text-decoration: none; }
.book-title:hover { color: var(--accent); text-decoration: underline; }
.fname { max-width: 22em; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.nowrap { white-space: nowrap; }
.ops { width: 1%; text-align: right; white-space: nowrap; }
tr.picked td { background: var(--accent-weak); }
tr.picked:hover td { background: var(--accent-weak); }
@media (max-width: 1000px) { .col-file { display: none; } }
@media (max-width: 700px) { .col-date { display: none; } }
</style>
