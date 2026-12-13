<script setup>
// 问题报告（guide/07 §6.4）：默认按规则分组（一条规则一张卡片，各文件逐行列出）；也可切换为按文件分组
// （全书级问题置顶，每条问题一张卡片）。都带修改提示、规范条目、命中列表与豁免操作。
import { ref, computed, watch, nextTick } from 'vue'
import { api } from '../api.js'

const props = defineProps({
  report: { type: Object, required: true },
  pid: { type: String, required: true },
  busy: { type: Boolean, default: false },
})
const emit = defineEmits(['changed'])

const SEV = { error: '错误', warning: '警告', info: '提示' }
const FIX = { auto: '可自动修', suggest: '需确认', llm: '需大模型', manual: '需人工' }
const CATS = { STR: '结构', SEM: '语义', STY: '样式', TYP: '排版', TXT: '文本', RES: '资源', A11Y: '无障碍' }
const DOCS = {
  '01': '01_容器包文档与导航.md', '02': '02_内容文档与语义结构.md', '03': '03_CSS与中文排版规范.md',
  '04': '04_排版样式模板库.md', '05': '05_图片与字体资源.md', '06': '06_中文文本规范化.md', '07': '07_质检清单.md',
}
const REPO = 'https://github.com/Ikeltis/epub-typesetter/blob/main/guide/'

const sev = ref('')
const cat = ref('')
const showWaived = ref(true)
const error = ref('')

const items = computed(() => (props.report.issues || []).filter((d) =>
  (!sev.value || d.severity === sev.value)
  && (!cat.value || d.rule_id.startsWith(cat.value + '-'))
  && (showWaived.value || d.status !== 'waived')))

const groups = computed(() => {
  const m = new Map()
  for (const d of items.value) {
    const k = d.file ?? ''
    if (!m.has(k)) m.set(k, [])
    m.get(k).push(d)
  }
  return [...m.entries()].map(([file, list]) => ({ file, list }))   // 后端已按文件自然排序
})

// 按规则分组：同一条规则在各文件的命中合成一张卡片（提示、规范只出现一次），文件逐行列在卡片里
const view = ref(localStorage.getItem('issueView') || 'rule')
watch(view, (v) => localStorage.setItem('issueView', v))
const SEV_RANK = { error: 0, warning: 1, info: 2 }
const byRule = computed(() => {
  const m = new Map()
  for (const d of items.value) {
    if (!m.has(d.rule_id)) m.set(d.rule_id, [])
    m.get(d.rule_id).push(d)
  }
  return [...m.entries()].map(([rule, list]) => {
    const open = list.filter((d) => d.status !== 'waived')
    const sev = (open.length ? open : list).reduce((a, d) => (SEV_RANK[d.severity] < SEV_RANK[a] ? d.severity : a), 'info')
    const sameHint = list.every((d) => d.hint === list[0].hint)      // 提示可以按问题定制，不一致时逐行显示
    return { rule, list, first: list[0], sev, sameHint, open: open.length, hits: list.reduce((n, d) => n + (d.hit_count || 1), 0) }
  }).sort((a, b) => (!a.open - !b.open) || SEV_RANK[a.sev] - SEV_RANK[b.sev] || b.hits - a.hits || (a.rule < b.rule ? -1 : 1))
})
const expanded = ref({})          // 按规则视图里展开了命中位置的那一行（问题 key）

const specHref = (s) => (DOCS[s.slice(0, 2)] ? REPO + encodeURIComponent(DOCS[s.slice(0, 2)]) : null)
const openCount = (list) => list.filter((d) => d.status !== 'waived').length

// ---------- 豁免对话框 ----------
const dlg = ref(null)          // { issue, hit, scope, reason }
const reasonBox = ref(null)
let opener = null              // 关闭对话框后把焦点还给打开它的按钮

function openDialog(issue, hit = null) {
  opener = document.activeElement
  dlg.value = { issue, hit, scope: hit ? 'here' : (issue.file ? 'file' : 'book'), reason: '' }
  error.value = ''
  nextTick(() => reasonBox.value?.focus())
}
function closeDialog() {
  dlg.value = null
  nextTick(() => opener?.focus?.())
}
// 焦点留在对话框内：Tab 到最后一个控件后回到第一个
function trapTab(e) {
  const els = [...e.currentTarget.querySelectorAll('button, input, textarea, select, a[href]')].filter((x) => !x.disabled)
  if (!els.length) return
  const [first, last] = [els[0], els[els.length - 1]]
  if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus() }
  else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus() }
}

function whereOf(hit) {
  if (hit.anchor) return { selector: hit.selector, anchor: hit.anchor }
  if (hit.selector && !hit.selector.startsWith('body ')) return { selector: hit.selector }
  return hit.xpath ? { xpath: hit.xpath } : null
}

async function saveWaiver() {
  const { issue, hit, scope, reason } = dlg.value
  if (!reason.trim()) return
  const w = { rule: issue.rule_id, reason: reason.trim() }
  if (scope !== 'book' && issue.file) w.file = issue.file
  if (scope === 'here' && hit) w.where = whereOf(hit)
  try {
    await api.addWaiver(props.pid, w)
    closeDialog()
    emit('changed')
  } catch (e) { error.value = e.message }
}

async function unwaive(wid) {
  try {
    await api.removeWaiver(props.pid, wid)
    emit('changed')
  } catch (e) { error.value = e.message }
}
</script>

<template>
  <div class="row bar">
    <div class="row tallies num">
    <span class="badge error">错误 {{ report.summary.error }}</span>
    <span class="badge warning">警告 {{ report.summary.warning }}</span>
    <span class="badge">提示 {{ report.summary.info }}</span>
    <span class="badge waived">已豁免 {{ report.summary.waived }}</span>
    <span class="faint small">能自动修 {{ report.summary.auto_fixable }}</span>
    </div>
    <span class="spacer"></span>
    <div class="seg" role="group" aria-label="分组方式">
      <button :aria-pressed="view === 'rule'" @click="view = 'rule'">按规则</button>
      <button :aria-pressed="view === 'file'" @click="view = 'file'">按文件</button>
    </div>
    <select v-model="sev" class="sm" aria-label="按严重度筛选"><option value="">全部严重度</option><option v-for="(n, k) in SEV" :key="k" :value="k">{{ n }}</option></select>
    <select v-model="cat" class="sm" aria-label="按类别筛选"><option value="">全部类别</option><option v-for="(n, k) in CATS" :key="k" :value="k">{{ n }}</option></select>
    <label class="small check"><input v-model="showWaived" type="checkbox" /> 显示已豁免</label>
  </div>
  <p v-if="error && !dlg" class="notice error" role="alert">{{ error }}</p>
  <p v-if="!items.length" class="notice ok">{{ (report.issues || []).length ? '没有符合筛选条件的问题。' : '没有发现问题。' }}</p>

  <template v-if="view === 'rule'">
    <div v-for="g in byRule" :key="g.rule" class="issue rule" :class="{ waived: !g.open }">
      <div class="row">
        <span v-if="!g.open" class="badge waived">已豁免</span>
        <span v-else class="badge" :class="g.sev">{{ SEV[g.sev] }}</span>
        <code>{{ g.rule }}</code>
        <strong class="rtitle">{{ g.first.title || g.first.message }}</strong>
        <span class="muted small">{{ g.list.length > 1 ? `${g.list.length} 个文件，` : '' }}共 {{ g.hits }} 处</span>
        <span class="spacer"></span>
        <span class="badge fix" :class="g.first.fix_level">{{ FIX[g.first.fix_level] || g.first.fix_level }}</span>
      </div>
      <p v-if="g.sameHint && g.first.hint" class="hint">{{ g.first.hint }}</p>
      <p v-if="g.first.spec.length" class="small muted">规范：
        <template v-for="(s, i) in g.first.spec" :key="s"><template v-if="i">、</template><a v-if="specHref(s)" :href="specHref(s)" target="_blank" rel="noopener">{{ s }}</a><span v-else>{{ s }}</span></template>
      </p>
      <table class="files"><tbody>
        <template v-for="d in g.list" :key="d.key">
          <tr :class="{ waived: d.status === 'waived' }">
            <td class="mono small fname">{{ d.file || '（全书）' }}</td>
            <td class="small">{{ d.message }}
              <div v-if="!g.sameHint && d.hint" class="hint">{{ d.hint }}</div>
              <span v-if="d.severity !== g.sev && d.status !== 'waived'" class="badge" :class="d.severity">{{ SEV[d.severity] }}</span>
              <span v-if="d.fix_level !== g.first.fix_level" class="badge fix" :class="d.fix_level">{{ FIX[d.fix_level] || d.fix_level }}</span>
              <span v-if="d.status === 'waived'" class="badge waived">已豁免</span>
              <span v-if="d.status === 'partial' || d.status === 'skipped'" class="muted">（其中 {{ d.waived_count }} 处已豁免）</span>
              <span v-if="d.status === 'skipped'" class="badge warning" title="这条规则的修复不能只避开已豁免的部分，所以整条没有修">部分豁免，未修</span>
              <div v-for="w in d.waivers" :key="w.id" class="muted">
                豁免 {{ w.id }}：{{ w.reason }}
                <button class="link" :disabled="busy" @click="unwaive(w.id)">取消豁免</button>
              </div>
            </td>
            <td class="act">
              <button v-if="d.hits.some((h) => h.xpath || h.snippet)" class="link" :aria-expanded="!!expanded[d.key]" @click="expanded[d.key] = !expanded[d.key]">
                {{ expanded[d.key] ? '收起' : '位置' }}<template v-if="d.hit_count > 1">（{{ d.hit_count }}）</template></button>
              <button v-if="d.status !== 'waived' && d.rule_id !== 'STR-024'" class="link" :disabled="busy" @click="openDialog(d)">忽略…</button>
            </td>
          </tr>
          <tr v-if="expanded[d.key]" class="hitrow"><td colspan="3">
            <table><tbody>
              <tr v-for="(h, i) in d.hits" :key="i" :class="{ waived: h.waived }">
                <td class="mono small loc">{{ h.line ?? h.xpath }}</td>
                <td class="mono small break">{{ h.snippet }}</td>
                <td class="act">
                  <span v-if="h.waived" class="badge waived">已豁免</span>
                  <button v-else-if="h.xpath" class="link" :disabled="busy" @click="openDialog(d, h)">忽略此处</button>
                </td>
              </tr>
            </tbody></table>
            <p v-if="d.hits_truncated" class="muted small">另有 {{ d.hits_truncated }} 处未列出（命令行 <code>check --hits all</code> 可看全部）</p>
          </td></tr>
        </template>
      </tbody></table>
    </div>
  </template>

  <details v-for="g in (view === 'file' ? groups : [])" :key="g.file" :open="g.file === '' || items.length <= 30">
    <summary class="row">
      <strong :class="{ mono: g.file }">{{ g.file || '（全书）' }}</strong>
      <span class="spacer"></span>
      <span class="muted small">{{ openCount(g.list) }} 条<template v-if="openCount(g.list) < g.list.length">，已豁免 {{ g.list.length - openCount(g.list) }}</template></span>
    </summary>

    <div v-for="d in g.list" :key="d.key" class="issue" :class="{ waived: d.status === 'waived' }">
      <div class="row">
        <span v-if="d.status === 'waived'" class="badge waived">已豁免</span>
        <span v-else class="badge" :class="d.severity">{{ SEV[d.severity] }}</span>
        <code :title="d.title">{{ d.rule_id }}</code>
        <span>{{ d.message }}</span>
        <span v-if="d.hit_count > 1" class="muted small">{{ d.hit_count }} 处</span>
        <span v-if="d.status === 'partial' || d.status === 'skipped'" class="muted small">其中 {{ d.waived_count }} 处已豁免</span>
        <span v-if="d.status === 'skipped'" class="badge warning" title="这条规则的修复不能只避开已豁免的部分，所以整条没有修">部分豁免，未修</span>
        <span class="spacer"></span>
        <span class="badge fix" :class="d.fix_level">{{ FIX[d.fix_level] || d.fix_level }}</span>
      </div>
      <p v-if="d.hint" class="hint">{{ d.hint }}</p>
      <p v-if="d.spec.length" class="small muted">规范：
        <template v-for="(s, i) in d.spec" :key="s"><template v-if="i">、</template><a v-if="specHref(s)" :href="specHref(s)" target="_blank" rel="noopener">{{ s }}</a><span v-else>{{ s }}</span></template>
      </p>
      <p v-for="w in d.waivers" :key="w.id" class="small muted">
        豁免 {{ w.id }}：{{ w.reason }}
        <button class="link" :disabled="busy" @click="unwaive(w.id)">取消豁免</button>
      </p>
      <details v-if="d.hits.some((h) => h.xpath || h.snippet)" class="hits">
        <summary class="small muted">命中位置</summary>
        <table><tbody>
          <tr v-for="(h, i) in d.hits" :key="i" :class="{ waived: h.waived }">
            <td class="mono small loc">{{ h.line ?? h.xpath }}</td>
            <td class="mono small break">{{ h.snippet }}</td>
            <td class="act">
              <span v-if="h.waived" class="badge waived">已豁免</span>
              <button v-else-if="h.xpath" class="link" :disabled="busy" @click="openDialog(d, h)">忽略此处</button>
            </td>
          </tr>
        </tbody></table>
        <p v-if="d.hits_truncated" class="muted small">另有 {{ d.hits_truncated }} 处未列出（命令行 <code>check --hits all</code> 可看全部）</p>
      </details>
      <div v-if="d.status !== 'waived' && d.rule_id !== 'STR-024'" class="row">
        <button class="sm" :disabled="busy" @click="openDialog(d)">忽略此问题…</button>
      </div>
    </div>
  </details>

  <div v-if="dlg" class="overlay" @click.self="closeDialog" @keydown.esc="closeDialog">
    <form class="dialog" role="dialog" aria-modal="true" aria-labelledby="waive-title" @submit.prevent="saveWaiver" @keydown.tab="trapTab">
      <h2 id="waive-title">忽略此问题</h2>
      <p class="small"><code>{{ dlg.issue.rule_id }}</code> {{ dlg.issue.message }}</p>
      <p class="small muted mono">{{ dlg.issue.file || '（全书）' }}</p>
      <fieldset>
        <legend class="small muted">范围</legend>
        <label v-if="dlg.hit" class="check"><input v-model="dlg.scope" type="radio" name="scope" value="here" /> 仅此处
          <span class="muted small mono">{{ dlg.hit.anchor ? `文字「${dlg.hit.anchor.quote}」` : (dlg.hit.selector || dlg.hit.xpath) }}</span></label>
        <label v-if="dlg.issue.file" class="check"><input v-model="dlg.scope" type="radio" name="scope" value="file" /> 此文件内同类问题</label>
        <label class="check"><input v-model="dlg.scope" type="radio" name="scope" value="book" /> 全书同类问题</label>
      </fieldset>
      <label class="small reason-label">理由（必填，供日后核对）
        <textarea ref="reasonBox" v-model="dlg.reason" name="reason" rows="3" autocomplete="off" placeholder="例如：作者有意在此留出空白…" required></textarea>
      </label>
      <p class="muted small">被忽略的问题仍会在报告里显示为「已豁免」，下次修复时跳过对应的自动修复。</p>
      <p v-if="error" class="notice error" role="alert">{{ error }}</p>
      <div class="row">
        <span class="spacer"></span>
        <button type="button" @click="closeDialog">取消</button>
        <button class="primary" type="submit" :disabled="!dlg.reason.trim()">保存豁免</button>
      </div>
    </form>
  </div>
</template>

<style scoped>
.bar { flex-wrap: wrap; gap: 10px 14px; margin-bottom: 6px; padding-bottom: 12px; border-bottom: 1px solid var(--rule); }
.tallies { gap: 14px; }
.issue { padding: 18px 0; border-bottom: 1px solid var(--rule); }
.issue:last-of-type { border-bottom: none; }
.issue .row { gap: 10px; }
.issue.waived { opacity: .55; }
.issue > p { margin: 8px 0; }
.rtitle { font-weight: 650; font-size: 15px; }
.badge.waived { color: var(--ink-3); }
.badge.fix { padding: 0 7px; border-radius: 3px; background: var(--sheet-2); }
.badge.fix::before { display: none; }
.badge.fix.auto { background: var(--lv-wash); color: var(--lv); }
.badge.fix.suggest { background: var(--huang-wash); color: var(--huang); }
.badge.fix.llm { background: var(--zi-wash); color: var(--zi); }
.hits { border-top: none; padding: 4px 0; }
tr.waived td { color: var(--ink-3); }
.loc { width: 1%; white-space: nowrap; }
.act { width: 1%; white-space: nowrap; text-align: right; }
.files { margin-top: 8px; }
.files > tbody > tr > td { padding: 7px 8px; }
.files > tbody > tr > td:first-child { padding-left: 0; }
.files tr:last-child > td { border-bottom: none; }
.fname { width: 1%; white-space: nowrap; color: var(--ink-2); }
.hitrow > td { background: var(--sheet-2); padding: 4px 10px 8px; }
.hitrow table td { padding: 5px 8px; }
.dialog fieldset { display: flex; flex-direction: column; gap: 6px; }
.dialog legend { margin-bottom: 4px; }
.reason-label { display: flex; flex-direction: column; gap: 4px; }
.dialog textarea { width: 100%; }
.dialog p { margin: 0; }
</style>
