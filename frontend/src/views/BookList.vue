<script setup>
import { ref, computed, nextTick, onMounted, onUnmounted } from 'vue'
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

// ---- 改书名：就地编辑；存在 custom_title，下次「生成」时写进书里（元数据与目录）。留空 = 恢复原书名 ----
const editing = ref('')            // 正在改名的书 id
const draft = ref('')
const saving = ref(false)
const titleInput = ref(null)
const originalTitle = (b) => b.original_title || (b.custom_title ? '' : b.title)
async function startEdit(b) {
  editing.value = b.id
  draft.value = b.title || ''
  await nextTick()
  const el = Array.isArray(titleInput.value) ? titleInput.value[0] : titleInput.value
  el?.focus(); el?.select()
}
async function saveTitle(b) {
  if (saving.value) return
  saving.value = true
  try {
    const m = await api.saveTitle(b.id, draft.value)
    Object.assign(b, m)
    editing.value = ''
    error.value = ''
  } catch (e) { error.value = `《${bookName(b)}》的书名没有保存：${e.message}` }
  saving.value = false
}

onMounted(load)
onUnmounted(() => clearTimeout(timer))
</script>

<template>
  <h1 class="page-title">书库</h1>
  <p class="lede">上传的书会先做一次体检。原件留着不动，每次修出来的都是新的一份。</p>

  <section class="dropzone drop" :class="{ dragging }" aria-label="上传电子书"
           @dragover.prevent="dragging = true" @dragleave="onLeave" @drop.prevent="onDrop">
    <p class="drop-main">
      {{ dragging ? '松手即可上传' : '把书拖到这里，或' }}
      <label v-if="!dragging" class="btn primary sm pick" :class="{ disabled: uploading }">
        <input type="file" class="sr-only" :accept="UPLOAD_EXTS.join(',')" multiple
               :disabled="uploading" @change="upload($event.target.files); $event.target.value = ''" />
        <span v-if="uploading" class="spinner" aria-hidden="true"></span>{{ uploading ? '上传中…' : '选择文件' }}
      </label>
    </p>
    <p class="drop-note faint small">EPUB 和 TXT 直接处理；Kindle 的 MOBI、AZW、AZW3 先转成 EPUB，带 DRM 的转不了。TXT 按「第X章」这类写法分章。</p>
  </section>
  <p v-if="error" class="notice error" role="alert">{{ error }}</p>

  <section class="shelf" aria-labelledby="shelf-title">
    <div class="shelf-head">
      <h2 id="shelf-title" class="section-title">我的书</h2>
      <span v-if="books.length" class="faint num">{{ count(books.length) }} 本，共 {{ size(totalSize) }}</span>
      <span class="spacer"></span>
      <div v-if="picked.length" class="row selbar" role="status">
        <span class="num">已选 {{ picked.length }} 本（{{ size(pickedSize) }}）</span>
        <button class="danger sm" :disabled="deleting" @click="removeBooks(picked)">
          <span v-if="deleting" class="spinner" aria-hidden="true"></span>{{ deleting ? '删除中…' : '删除所选' }}</button>
        <button class="quiet sm" :disabled="deleting" @click="toggleAll(false)">取消选择</button>
      </div>
    </div>

    <div v-if="!books.length" class="empty sheet">
      <p>书库还是空的。</p>
      <p class="small">把一本 EPUB 拖到上面，体检完就能在这里打开它。</p>
    </div>
    <div v-else class="table-wrap sheet">
      <table class="books">
        <thead><tr>
          <th class="chk"><input type="checkbox" aria-label="全选（正在处理的书除外）" :checked="allPicked"
                                 :disabled="!deletable.length || deleting" @change="toggleAll($event.target.checked)" /></th>
          <th>书名</th><th class="col-src">来源</th><th class="num">大小</th><th class="col-date">上传于</th><th>状态</th>
          <th><span class="sr-only">操作</span></th></tr></thead>
        <tbody>
          <tr v-for="b in books" :key="b.id" class="clickable" :class="{ picked: selected.has(b.id) }" @click="open(b.id)">
            <td class="chk" @click.stop>
              <input type="checkbox" :checked="selected.has(b.id)" :disabled="busy(b) || deleting"
                     :aria-label="busy(b) ? `《${bookName(b)}》正在处理中，不能选` : `选中《${bookName(b)}》`"
                     @change="toggle(b, $event.target.checked)" /></td>
            <td class="title-cell">
              <form v-if="editing === b.id" class="title-edit" @click.stop @submit.prevent="saveTitle(b)">
                <input ref="titleInput" v-model="draft" class="book-text" maxlength="200" :aria-label="`《${bookName(b)}》的新书名`"
                       :placeholder="originalTitle(b) ? `留空恢复原书名：${originalTitle(b)}` : '书名'"
                       @keydown.esc.prevent="editing = ''" />
                <button class="primary sm" type="submit" :disabled="saving">保存</button>
                <button class="quiet sm" type="button" @click="editing = ''">取消</button>
              </form>
              <template v-else>
                <a :href="`#/book/${b.id}`" class="book-title book-text" :title="b.filename" @click.stop>{{ b.title || b.filename }}</a>
                <span v-if="b.custom_title" class="tag renamed small"
                      :title="`原书名：${originalTitle(b) || '（无）'}。新书名在下次生成时写进书里`">已改名</span>
              </template>
              <div class="author">{{ b.author || '作者不详' }}</div></td>
            <td class="col-src small muted nowrap">EPUB {{ b.version || '?' }}<template v-if="b.source_format"><br><span class="faint">由 {{ b.source_format.toUpperCase() }} 转换</span></template></td>
            <td class="num small">{{ size(b.size) }}</td>
            <td class="col-date small muted nowrap"><time :datetime="isoTime(b.created)">{{ dateTime(b.created) }}</time></td>
            <td class="nowrap"><StatusBadge :status="b.status" /></td>
            <td class="ops nowrap" @click.stop>
              <button class="link" :disabled="busy(b) || deleting || editing === b.id"
                      :aria-label="busy(b) ? `《${bookName(b)}》正在处理中，不能改名` : `修改《${bookName(b)}》的书名`"
                      @click="startEdit(b)">改名</button>
              <button class="link danger" :disabled="busy(b) || deleting"
                      :aria-label="busy(b) ? `《${bookName(b)}》正在处理中，不能删除` : `删除《${bookName(b)}》`"
                      @click="removeBooks([b])">删除</button></td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>

<style scoped>
.drop { display: flex; flex-direction: column; align-items: center; gap: 4px; padding: 26px 20px; margin-bottom: 14px;
  border-radius: var(--r); background: var(--sheet); text-align: center; }
.drop-main { margin: 0; font-size: var(--t1); display: flex; align-items: center; gap: 12px; flex-wrap: wrap; justify-content: center; }
.drop-note { margin: 0; max-width: 46em; }
.pick { cursor: pointer; font-size: var(--t0); min-height: 32px; padding: 5px 14px; }
.pick:focus-within { box-shadow: var(--ring); }
.pick.disabled { opacity: .6; pointer-events: none; }

.shelf { margin-top: 36px; }
.shelf-head { display: flex; align-items: baseline; gap: 14px; margin-bottom: 10px; min-height: 30px; flex-wrap: wrap; }
.shelf-head .section-title { margin: 0; }
.selbar { gap: 8px; font-size: 13px; }
.books td { vertical-align: middle; padding-top: 12px; padding-bottom: 12px; }
.books tr:last-child td { border-bottom: none; }
.chk { width: 1%; padding-left: 16px; padding-right: 4px; }
.book-title { font-size: var(--t1); font-weight: 600; color: var(--ink); text-decoration: none; line-height: 1.4; }
.book-title:hover { color: var(--cover); }
.title-edit { display: flex; gap: 6px; align-items: center; flex-wrap: wrap; }
.title-edit input { flex: 1 1 16em; min-width: 0; font-size: var(--t1); font-weight: 600; }
.renamed { margin-left: 6px; vertical-align: 2px; cursor: help; }
.ops .link + .link { margin-left: 12px; }
.author { color: var(--ink-2); font-size: 13px; margin-top: 1px; }
.ops { width: 1%; text-align: right; padding-right: 16px; }
tr.picked td, tr.picked:hover td { background: var(--cover-wash); }
@media (max-width: 760px) { .col-date, .col-src { display: none; } }
</style>
