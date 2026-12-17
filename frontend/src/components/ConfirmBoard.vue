<script setup>
// 语义确认板：上次排版重建时程序做的判断，用户改完点「按确认结果重新生成」（board.py）。
import { ref, computed, watch, onMounted, onUnmounted } from 'vue'
import { api } from '../api.js'
import { usd } from '../format.js'

const props = defineProps({ pid: { type: String, required: true }, busy: Boolean, stamp: { type: Number, default: 0 } })
const emit = defineEmits(['rebuild', 'started'])

const data = ref(null)
const error = ref('')
const saving = ref(false)
const d = ref({ clusters: {}, kinds: {}, items: {}, heads: {}, matter: {}, alts: {}, titles: {}, drop: {} })   // 正在编辑的决定
const open = ref({})                                     // 展开的结构类别
const showSmall = ref(false)

async function load() {
  try {
    data.value = await api.board(props.pid)
    d.value = { heads: {}, matter: {}, alts: {}, titles: {}, drop: {}, ...JSON.parse(JSON.stringify(data.value.decisions)) }
    error.value = ''
  } catch (e) { data.value = null; error.value = e.message }
}
watch(() => props.stamp, load, { immediate: true })

const clusters = computed(() => (data.value?.clusters || []).filter((c) => showSmall.value || c.count >= 3 || c.body || c.decided))
const hiddenClusters = computed(() => (data.value?.clusters || []).length - clusters.value.length)

// ---- 簇 ----
const clusterRole = (c) => d.value.clusters[c.key] ?? c.role
function setCluster(c, role) {
  if (role === c.role && !c.decided) delete d.value.clusters[c.key]
  else d.value.clusters[c.key] = role
}

// ---- 结构 ----
function kindOn(k) { return d.value.kinds[k.kind] ?? true }
function itemOn(k, it) { return d.value.items[it.key] ?? kindOn(k) }
function toggleKind(k, on) {
  d.value.kinds[k.kind] = on
  for (const it of k.items) delete d.value.items[it.key]          // 整类设定覆盖逐条
}
function toggleItem(k, it, on) {
  if (on === kindOn(k)) delete d.value.items[it.key]
  else d.value.items[it.key] = on
}
const offCount = (k) => k.items.filter((it) => !itemOn(k, it)).length

// ---- 建议 ----
const actionable = computed(() => (data.value?.suggestions || []).filter((s) => s.actionable))
const notes = computed(() => (data.value?.suggestions || []).filter((s) => !s.actionable))
const suggOn = (s) => d.value.items[s.key] ?? false
function toggleSugg(s, on) {
  if (on) d.value.items[s.key] = true
  else delete d.value.items[s.key]
}

const dirty = computed(() => data.value && JSON.stringify(d.value) !== JSON.stringify(data.value.decisions))
const changed = computed(() => Object.keys(d.value.clusters).length + Object.keys(d.value.kinds).length
  + Object.keys(d.value.items).length + Object.keys(d.value.heads).length + Object.keys(d.value.matter).length
  + Object.keys(d.value.alts).length + Object.keys(d.value.titles).length + Object.keys(d.value.drop).length)

// ---- 图片描述草稿 ----
const altShown = ref(60)
const altDraft = ref({})                    // 正在编辑但未采纳的文字
const altText = (a) => altDraft.value[a.key] ?? d.value.alts[a.key] ?? a.alt
const altAdopted = (a) => a.key in d.value.alts
function adoptAlt(a, on = true) {
  if (on) d.value.alts[a.key] = altText(a)
  else delete d.value.alts[a.key]
}
const assetUrl = (path) => `/api/books/${props.pid}/asset?path=${encodeURIComponent(path)}`
const altPending = computed(() => (data.value?.alts || []).filter((a) => !a.decorative && !altAdopted(a)))

// ---- 标题层级与辅文 ----
const HEAD_KINDS = [['part', '部'], ['chapter', '章'], ['section', '节'], ['subsection', '小节'], ['para', '不是标题']]
const MATTER = [['', '正文章节'], ['preface', '前言/序'], ['foreword', '他序'], ['introduction', '导言'], ['prologue', '楔子'],
  ['epilogue', '尾声'], ['afterword', '后记/跋'], ['acknowledgments', '致谢'], ['appendix', '附录'],
  ['bibliography', '参考文献'], ['glossary', '术语表'], ['dedication', '献辞'], ['epigraph', '题词'], ['copyright', '版权页']]
const headLabel = (k) => HEAD_KINDS.find((x) => x[0] === k)?.[1] || k
const matterLabel = (k) => MATTER.find((x) => x[0] === k)?.[1] || k
const headKind = (h) => d.value.heads[h.key] ?? h.kind
const headMatter = (h) => d.value.matter[h.key] ?? h.matter
function setHead(h, v) { if (v === h.kind && !h.decided) delete d.value.heads[h.key]; else d.value.heads[h.key] = v }
function setMatter(h, v) { if (v === h.matter && !h.decided_matter) delete d.value.matter[h.key]; else d.value.matter[h.key] = v }
const headDiffers = (h) => h.llm && (h.llm.kind !== headKind(h) || (h.llm.matter || '') !== (headMatter(h) || '')
  || (h.llm.title && h.llm.title !== titleOf(h)))
function adoptHead(h) {
  if (!h.llm) return
  setHead(h, h.llm.kind)
  if (h.llm.matter || headMatter(h)) setMatter(h, h.llm.matter || '')
  if (h.llm.title) setTitle(h, h.llm.title)   // 大模型建议的名称（原书章号笔误、标题里的无意义文字）
}
const showHeads = ref(false)
const HEAD_PAGE = 600                        // 一次渲染的标题行数（每行有输入框和下拉框，长篇连载可达上千章）
const headLimit = ref(HEAD_PAGE)
const headQuery = ref('')
const headTouched = (h) => h.key in d.value.heads || h.key in d.value.matter || h.key in d.value.titles || h.key in d.value.drop
const headsShown = computed(() => {
  const q = headQuery.value.trim()
  const all = data.value?.heads || []
  if (q) return all.filter((h) => (h.full || h.text).includes(q) || (d.value.titles[h.key] || '').includes(q))
  return all.filter((h) => showHeads.value || h.llm || headTouched(h) || h.dropped || dropState.value[h.key])
})

// ---- 改标题文字、删章节（重建时：删到下一个同级或更高级标题之前，部连同其中各章） ----
const titleOf = (h) => d.value.titles[h.key] ?? h.full ?? h.text
function setTitle(h, v) {
  v = v.trim()
  if (!v || v === (h.full ?? h.text)) delete d.value.titles[h.key]
  else d.value.titles[h.key] = v
}
const RANK = { part: 0, chapter: 1, section: 2, subsection: 3 }
// 按当前（含未保存的）决定推算每个标题的删除状态：self 自己勾了删除，parent 随上级一起删
const dropState = computed(() => {
  const out = {}
  let active = null
  for (const h of data.value?.heads || []) {
    const r = RANK[headKind(h)]
    if (r === undefined) continue
    if (active !== null && r <= active) active = null
    if (d.value.drop[h.key]) { out[h.key] = 'self'; if (active === null) active = r }
    else if (active !== null) out[h.key] = 'parent'
  }
  return out
})
function setDrop(h, on) { if (on) d.value.drop[h.key] = true; else delete d.value.drop[h.key] }
const dropCount = computed(() => Object.values(dropState.value).filter((v) => v === 'self').length)

async function save() {
  saving.value = true
  try {
    await api.saveDecisions(props.pid, d.value)
    emit('rebuild')
  } catch (e) { error.value = e.message } finally { saving.value = false }
}
// 顶栏的「按确认结果重新生成」也走这里：有没保存的改动时先存再重建
// （dirty 按 JSON 原文比，键序不同也算改过，只适合控制按钮能不能点；这里按内容比）
const KINDS = ['clusters', 'kinds', 'items', 'heads', 'matter', 'alts', 'titles', 'drop']
const canon = (x) => JSON.stringify(KINDS.map((k) => Object.entries(x?.[k] || {}).sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0))))
const unsaved = computed(() => !!data.value && canon(d.value) !== canon(data.value.decisions))
defineExpose({ save, unsaved })
const warnLeave = (e) => { if (unsaved.value) { e.preventDefault(); e.returnValue = '' } }
onMounted(() => window.addEventListener('beforeunload', warnLeave))
onUnmounted(() => window.removeEventListener('beforeunload', warnLeave))
function reset() { d.value = { clusters: {}, kinds: {}, items: {}, heads: {}, matter: {}, alts: {}, titles: {}, drop: {} } }

// ---- 大模型 ----
const llmTasks = ref({ clusters: true, structures: true, heads: true, alts: false })
const roleLabel = (r) => data.value?.roles.find((x) => x.value === r)?.label || r
const pct = (c) => `${Math.round(c * 100)}%`
async function runLlm() {
  error.value = ''
  try {
    await api.runLlm(props.pid, Object.keys(llmTasks.value).filter((k) => llmTasks.value[k]))
    emit('started')
  } catch (e) { error.value = e.message }
}
// 采纳：把大模型的判断写进待保存的决定（仍要点「按确认结果重新生成」）
function adoptCluster(c) { if (c.llm && c.llm.role !== 'other') setCluster(c, c.llm.role) }
function adoptItem(k, it) { if (it.llm) toggleItem(k, it, it.llm.accept) }
function adoptSugg(s) { if (s.llm) toggleSugg(s, s.llm.accept) }
const clusterDiffers = (c) => c.llm && c.llm.role !== 'other' && c.llm.role !== clusterRole(c)
const itemDiffers = (k, it) => it.llm && it.llm.accept !== itemOn(k, it)
const suggDiffers = (s) => s.llm && s.llm.accept !== suggOn(s)
const pending = computed(() => {
  if (!data.value?.llm) return 0
  let n = data.value.clusters.filter(clusterDiffers).length
  for (const k of data.value.structures) n += k.items.filter((it) => itemDiffers(k, it)).length
  n += (data.value.heads || []).filter(headDiffers).length + altPending.value.length
  return n + actionable.value.filter(suggDiffers).length
})
function adoptAll(min = 0.8) {
  for (const c of data.value.clusters) if (clusterDiffers(c) && c.llm.confidence >= min) adoptCluster(c)
  for (const k of data.value.structures) for (const it of k.items) if (itemDiffers(k, it) && it.llm.confidence >= min) adoptItem(k, it)
  for (const s of actionable.value) if (suggDiffers(s) && s.llm.confidence >= min) adoptSugg(s)
  for (const h of data.value.heads || []) if (headDiffers(h) && h.llm.confidence >= min) adoptHead(h)
  for (const a of altPending.value) if (a.confidence >= min) adoptAlt(a)
}
</script>

<template>
  <p v-if="error" class="notice error" role="alert">{{ error }}</p>
  <template v-if="data">
    <div class="row bar">
      <p class="muted small intro">
        这里是上次排版重建时程序替你做的判断。改完点顶栏的「按确认结果重新生成」；决定会保存，以后重建都按它来。
        A：原书已标明；B：按规范的识别信号自动改写；C：把握不够，默认不改。
      </p>
      <button class="sm" :disabled="busy || !changed" @click="reset" title="清空所有决定，回到程序默认（保存前不会生效）">恢复默认</button>
    </div>

    <section class="llm card-lite" aria-labelledby="llm-title">
      <div class="row">
        <h3 id="llm-title" class="llm-title">大模型分析</h3>
        <label class="small check"><input v-model="llmTasks.clusters" type="checkbox" /> 段落样式</label>
        <label class="small check"><input v-model="llmTasks.structures" type="checkbox" /> 结构与建议</label>
        <label class="small check" title="用重型模型，一次看全书标题"><input v-model="llmTasks.heads" type="checkbox" /> 标题层级与辅文</label>
        <label class="small check" title="把插图（缩到 1024 像素）发给轻量模型，最多 400 张"><input v-model="llmTasks.alts" type="checkbox" /> 图片描述</label>
        <span class="spacer"></span>
        <button class="sm" :disabled="busy || !Object.values(llmTasks).some(Boolean)" @click="runLlm">{{ data.llm ? '重新分析' : '开始分析' }}</button>
        <a href="#/settings" class="small">大模型设置</a>
      </div>
      <p class="muted small">会把每组、每处的几段样例（不是整本书）发给大模型；同样的内容只问一次。大模型只给建议，点「采纳」后才写进决定。</p>
      <template v-if="data.llm">
        <p class="small">
          {{ data.llm.models?.light }} / {{ data.llm.models?.heavy }}：调用 {{ data.llm.usage.calls }} 次，命中缓存 {{ data.llm.usage.cached }} 次<template v-if="data.llm.usage.blocked">，被接口方内容审核拦下 {{ data.llm.usage.blocked }} 条</template><template v-if="data.llm.usage.refused">，拒答 {{ data.llm.usage.refused }} 条</template>；
          按官方价估算约 {{ usd(data.llm.usage.cost, 4) }}<span class="muted">（{{ data.llm.base_url }}，走中转时以中转计费为准）</span>
        </p>
        <p v-for="(e, i) in data.llm.errors" :key="i" class="notice error small" role="alert">{{ e }}</p>
        <div v-if="pending" class="row">
          <span class="small">大模型的意见与当前决定不同的有 {{ pending }} 处。</span>
          <button class="sm" @click="adoptAll(0.8)">采纳置信度 ≥ 80% 的</button>
          <button class="sm" @click="adoptAll(0)">全部采纳</button>
        </div>
      </template>
    </section>

    <h3 class="section-title">段落样式（{{ data.clusters.length }} 组）</h3>
    <p class="muted small">原书样式相同的段落归为一组，可以整组改成别的角色。只列 3 段以上的组<template v-if="hiddenClusters">，另有 {{ hiddenClusters }} 个零散小组
      <button class="link" @click="showSmall = true">显示</button></template>。</p>
    <div class="table-wrap"><table class="clusters">
      <thead><tr><th>样例</th><th>原样式</th><th class="num">段数</th><th>角色</th><th v-if="data.llm">大模型</th></tr></thead>
      <tbody>
        <tr v-for="c in clusters" :key="c.key" :class="{ changed: c.key in d.clusters }">
          <td><div v-for="(s, i) in c.samples" :key="i" class="sample-row">
            <span class="sample book-text">{{ s.text }}</span>
            <span v-if="s.where" class="where small muted" :title="`${s.where}（文件 ${s.doc}）`">{{ s.where }}</span></div></td>
          <td class="small muted">{{ c.style }}<span v-if="c.body" class="tag lv">正文主流</span></td>
          <td class="num">{{ c.count }}</td>
          <td>
            <select class="sm" :value="clusterRole(c)" :aria-label="`这组段落（${c.count} 段）的角色`" @change="setCluster(c, $event.target.value)">
              <option v-for="r in data.roles" :key="r.value" :value="r.value">{{ r.label }}</option>
              <option v-if="!data.roles.some((r) => r.value === c.role)" :value="c.role">{{ c.role }}</option>
            </select>
          </td>
          <td v-if="data.llm" class="small llm-cell">
            <template v-if="c.llm">
              <span :title="c.llm.reason">{{ c.llm.role === 'other' ? '保持原判' : roleLabel(c.llm.role) }} <span class="muted">{{ pct(c.llm.confidence) }}</span></span>
              <button v-if="clusterDiffers(c)" class="link" @click="adoptCluster(c)">采纳</button>
              <div class="reason note-text">{{ c.llm.reason }}</div>
            </template>
            <span v-else class="muted">—</span>
          </td>
        </tr>
      </tbody>
    </table></div>

    <h3 class="section-title">标题与章节（{{ data.heads?.length || 0 }} 个）</h3>
    <p class="muted small">决定每个标题的级别、章一级的辅文类型（前言、后记等，影响语义标注和导航）；
      标题文字可以直接改（目录跟着变）；勾「删除」会删掉这个标题到下一个同级或更高级标题之间的全部内容（删部即连同其中各章），
      指向被删内容的链接只留文字，被别处引用的注释照常保留。
      默认只列大模型有意见或你改过的；<button class="link" :aria-pressed="showHeads" @click="showHeads = !showHeads">{{ showHeads ? '只看有意见的' : '列出全部标题' }}</button>。</p>
    <div class="row head-tools">
      <input v-model="headQuery" type="search" name="head-query" autocomplete="off" aria-label="按标题文字查找" placeholder="按标题文字查找，如「第三章」…" />
      <span v-if="dropCount" class="small warn-text">将删除 {{ dropCount }} 处章节</span>
    </div>
    <div v-if="headsShown.length" class="table-wrap"><table class="heads"><tbody>
      <tr v-for="h in headsShown.slice(0, headLimit)" :key="h.key"
          :class="{ changed: headTouched(h), off: dropState[h.key] }">
        <td class="chk">
          <label v-if="headKind(h) !== 'para' && dropState[h.key] !== 'parent'" class="small drop check"
                 :title="'删除这个标题及其下的内容' + (h.dropped === 'self' && h.drop_blocks ? `（上次删了 ${h.drop_blocks} 段）` : '')">
            <input type="checkbox" :checked="!!d.drop[h.key]" :aria-label="`删除「${titleOf(h)}」及其下的内容`" @change="setDrop(h, $event.target.checked)" /> 删除</label>
          <span v-else-if="dropState[h.key] === 'parent'" class="small muted">随上级删除</span>
        </td>
        <td class="title-cell">
          <input v-if="headKind(h) !== 'para'" class="title-input" :value="titleOf(h)" name="head-title" autocomplete="off" :aria-label="`标题文字（原为「${h.full || h.text}」）`"
                 :title="h.key in d.titles ? '原标题：' + (h.full || h.text) : '点击可改标题文字'"
                 @change="setTitle(h, $event.target.value)" />
          <template v-else>{{ h.text }}</template>
          <button v-if="h.key in d.titles" class="link" :aria-label="`还原标题为「${h.full || h.text}」`" @click="setTitle(h, '')">还原</button>
        </td>
        <td class="small muted mono">{{ h.doc }}</td>
        <td><select class="sm" :value="headKind(h)" :aria-label="`「${titleOf(h)}」的级别`" @change="setHead(h, $event.target.value)">
          <option v-for="[v, l] in HEAD_KINDS" :key="v" :value="v">{{ l }}</option></select></td>
        <td><select v-if="['chapter', 'part'].includes(headKind(h))" class="sm" :value="headMatter(h)" :aria-label="`「${titleOf(h)}」的辅文类型`" @change="setMatter(h, $event.target.value)">
          <option v-for="[v, l] in MATTER" :key="v" :value="v">{{ l }}</option></select></td>
        <td v-if="data.llm" class="small llm-cell">
          <template v-if="h.llm">
            {{ headLabel(h.llm.kind) }}<template v-if="h.llm.matter">，{{ matterLabel(h.llm.matter) }}</template>
            <template v-if="h.llm.title">，建议改名「{{ h.llm.title }}」</template>
            <span class="muted">{{ pct(h.llm.confidence) }}</span>
            <button v-if="headDiffers(h)" class="link" @click="adoptHead(h)">采纳</button>
            <div class="reason note-text">{{ h.llm.reason }}</div>
          </template>
        </td>
      </tr>
    </tbody></table></div>
    <p v-else-if="headQuery.trim()" class="muted small">没有找到包含「{{ headQuery.trim() }}」的标题。</p>
    <p v-if="headsShown.length > headLimit" class="row small more">
      <span class="muted">已显示 {{ headLimit }} 个，共 {{ headsShown.length }} 个</span>
      <button class="sm" @click="headLimit += HEAD_PAGE">再显示 {{ Math.min(HEAD_PAGE, headsShown.length - headLimit) }} 个</button>
      <button class="sm" @click="headLimit = headsShown.length">全部显示</button>
    </p>

    <template v-if="data.alts?.length">
      <h3 class="section-title">图片描述（大模型草稿，{{ data.alts.length }} 张）</h3>
      <p class="muted small">给读屏用的替代文字（alt）。可以先改文字再采纳；采纳的在重新生成时写进书里。标为装饰的图保持 alt 为空。</p>
      <div class="alts">
        <div v-for="a in data.alts.slice(0, altShown)" :key="a.key" class="alt" :class="{ adopted: altAdopted(a) }">
          <img :src="assetUrl(a.path)" loading="lazy" decoding="async" width="220" height="140" alt="" />
          <div class="small muted">{{ a.caption || '（无图注）' }}</div>
          <template v-if="a.decorative"><div class="small muted">大模型认为是装饰图，alt 留空</div></template>
          <template v-else>
            <textarea rows="3" name="alt" autocomplete="off" aria-label="图片描述（alt）" :value="altText(a)" @input="altDraft[a.key] = $event.target.value; if (altAdopted(a)) d.alts[a.key] = $event.target.value"></textarea>
            <label class="small check"><input type="checkbox" :checked="altAdopted(a)" @change="adoptAlt(a, $event.target.checked)" />
              采纳 <span class="muted">{{ pct(a.confidence) }}</span></label>
          </template>
        </div>
      </div>
      <p v-if="data.alts.length > altShown"><button class="sm" @click="altShown += 60">再显示 {{ Math.min(60, data.alts.length - altShown) }} 张</button></p>
    </template>

    <h3 class="section-title">识别出的结构</h3>
    <p v-if="!data.structures.length" class="muted small">这本书没有识别出诗歌、书信、列表等结构。</p>
    <div v-for="k in data.structures" :key="k.kind" class="kind">
      <div class="row">
        <label class="check"><input type="checkbox" :checked="kindOn(k)" @change="toggleKind(k, $event.target.checked)" />
          <strong>{{ k.label }}</strong></label>
        <span class="muted small">{{ k.total }} 处（<template v-for="(n, lv, i) in k.levels" :key="lv"><template v-if="i">、</template>{{ lv }} 级 {{ n }}</template>）</span>
        <span v-if="offCount(k)" class="tag huang">{{ offCount(k) }} 处不改写</span>
        <span class="spacer"></span>
        <button class="link" :aria-expanded="!!open[k.kind]" @click="open[k.kind] = !open[k.kind]">{{ open[k.kind] ? '收起' : '逐条查看' }}</button>
      </div>
      <table v-if="open[k.kind]" class="items"><tbody>
        <tr v-for="it in k.items.slice(0, 300)" :key="it.key" :class="{ off: !itemOn(k, it) }">
          <td class="chk"><input type="checkbox" :checked="itemOn(k, it)" :aria-label="`改写为${k.label}：${it.lines[0] || ''}`" @change="toggleItem(k, it, $event.target.checked)" /></td>
          <td class="mono small muted">{{ it.level }}</td>
          <td><div v-for="(l, i) in it.lines" :key="i" class="sample book-text">{{ l }}</div>
            <span v-if="it.count > it.lines.length" class="muted small">…共 {{ it.count }} 段</span></td>
          <td class="small muted where-col" :title="`文件 ${it.doc}`">{{ it.where || it.doc }}</td>
          <td v-if="data.llm" class="small llm-cell">
            <template v-if="it.llm">
              <span :class="it.llm.accept ? 'ok-text' : 'warn-text'">{{ it.llm.accept ? '成立' : '不成立' }}</span> <span class="muted">{{ pct(it.llm.confidence) }}</span>
              <button v-if="itemDiffers(k, it)" class="link" @click="adoptItem(k, it)">采纳</button>
              <div class="reason note-text">{{ it.llm.reason }}</div>
            </template>
          </td>
        </tr>
      </tbody></table>
      <p v-if="open[k.kind] && k.items.length > 300" class="muted small">只列前 300 处；可用上面的整类开关一次处理全部。</p>
    </div>

    <template v-if="actionable.length">
      <h3 class="section-title">建议（C 级，默认不改）</h3>
      <table class="items"><tbody>
        <tr v-for="s in actionable" :key="s.key" :class="{ off: !suggOn(s) }">
          <td class="chk"><input type="checkbox" :checked="suggOn(s)" :aria-label="`执行建议：${s.text}`" @change="toggleSugg(s, $event.target.checked)" /></td>
          <td class="tagcol"><span class="tag">{{ s.label }}</span></td>
          <td class="small">{{ s.text }}<div v-for="(l, i) in s.lines" :key="i" class="sample book-text muted">{{ l }}</div></td>
          <td class="small muted where-col" :title="`文件 ${s.doc}`">{{ s.where || s.doc }}</td>
          <td v-if="data.llm" class="small llm-cell">
            <template v-if="s.llm">
              <span :class="s.llm.accept ? 'ok-text' : 'warn-text'">{{ s.llm.accept ? '建议执行' : '不建议' }}</span> <span class="muted">{{ pct(s.llm.confidence) }}</span>
              <button v-if="suggDiffers(s)" class="link" @click="adoptSugg(s)">采纳</button>
              <div class="reason note-text">{{ s.llm.reason }}</div>
            </template>
          </td>
        </tr>
      </tbody></table>
    </template>
    <template v-if="notes.length">
      <h3 class="section-title">提示</h3>
      <ul class="small muted"><li v-for="(s, i) in notes" :key="i">{{ s.text }}</li></ul>
    </template>
  </template>
</template>

<style scoped>
.bar { gap: 12px; align-items: flex-start; margin-bottom: 4px; }
.intro { margin: 0; flex: 1; min-width: 16em; max-width: 52em; }
.llm-title { margin: 0; font-size: 15px; }
.tagcol { width: 1%; white-space: nowrap; }
.sample-row { display: flex; align-items: baseline; gap: 10px; min-width: 0; }
.sample-row .sample { flex: 0 1 auto; min-width: 0; }
.where { flex: 0 0 auto; max-width: 16em; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.where-col { max-width: 16em; overflow-wrap: anywhere; }
.sample { font-size: 14px; line-height: 1.6; max-width: 46em; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.clusters td:first-child { max-width: 0; width: 55%; }
.clusters td { vertical-align: top; }
tr.changed td { background: var(--cover-wash); }
.kind { border-top: 1px solid var(--rule); padding: 10px 0; }
.items td:nth-child(3) { max-width: 0; width: 70%; }
.chk { width: 1%; }
tr.off td { opacity: .5; }
tr.off td.llm-cell, tr.off td.chk { opacity: 1; }
.head-tools { gap: 12px; margin: 10px 0 6px; }
.head-tools input { width: min(22em, 100%); }
.heads td.title-cell { width: 50%; white-space: nowrap; }
.heads td { vertical-align: middle; }
.title-input.title-input { width: calc(100% - 3.5em); min-height: 30px; padding: 2px 6px; border-color: transparent; background: transparent;
  font-family: var(--serif); font-size: 15px; }
.title-input.title-input:hover { border-color: var(--rule); background: var(--sheet); }
.title-input.title-input:focus { border-color: var(--cover); background: var(--sheet); }
tr.changed .title-input { font-weight: 700; }
label.drop { white-space: nowrap; }
.more { gap: 8px; align-items: center; margin-top: 8px; }
/* 大模型：一道紫线标出「这是另一个声音」，不另起卡片 */
.card-lite { border-left: 2px solid var(--zi); padding: 4px 0 4px 16px; margin: 18px 0 8px; }
.card-lite p { margin: 6px 0; }
.llm-cell { width: 22%; }
.llm-cell > span:first-child { color: var(--zi); }
.reason { font-size: 13px; line-height: 1.5; color: var(--ink-2); }
.ok-text { color: var(--lv); }
.alts { display: grid; grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); gap: 18px; }
.alt { display: flex; flex-direction: column; gap: 6px; padding-top: 10px; border-top: 2px solid var(--rule); }
.alt.adopted { border-top-color: var(--cover); }
.alt img { width: 100%; height: 140px; object-fit: contain; background: var(--sheet-2); }
.alt textarea { width: 100%; font-size: 13px; }
.clusters .tag { margin-left: 6px; }
.kind .row { gap: 10px; }
</style>
