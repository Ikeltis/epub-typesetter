<script setup>
import { ref, computed, watch, onMounted, onUnmounted } from 'vue'
import { api, BUSY } from '../api.js'
import StatusBadge from '../components/StatusBadge.vue'
import IssueReport from '../components/IssueReport.vue'
import EpubcheckList from '../components/EpubcheckList.vue'
import ChangeLog from '../components/ChangeLog.vue'
import ConfirmBoard from '../components/ConfirmBoard.vue'
import RebuildOptions from '../components/RebuildOptions.vue'
import PreviewPanel from '../components/PreviewPanel.vue'
import { size as kb, dateShort as when, isoTime, usd } from '../format.js'

const props = defineProps({ id: String, initialTab: { type: String, default: '' } })
const data = ref(null)
const rules = ref({})
const error = ref('')
// 工作区：左侧导航选主区内容，预览是可随时开关的右侧面板。
// 旧地址 #/book/<id>/preview 仍有效：打开预览面板。没指定时，有确认板就进确认板，否则进概况
const TABS = ['overview', 'board', 'issues', 'changes', 'epubcheck', 'rebuild']
const tab = ref(TABS.includes(props.initialTab) ? props.initialTab : '')
const previewOpen = ref(props.initialTab === 'preview' || localStorage.getItem('previewOpen') === '1')
watch(previewOpen, (v) => localStorage.setItem('previewOpen', v ? '1' : '0'))
// 当前标签页写进地址，刷新后停在原处
watch(tab, (t) => { if (t) history.replaceState(null, '', `#/book/${props.id}/${t}`) })
// 手动改地址栏（或前进后退）时跟着切换。直接听 hashchange：App 的路由只在 hashchange 时更新，
// 切标签用的 replaceState 不触发它，App 里记的地址可能已过时，改回进入时的地址它会认为没变
function onHash() {
  const m = location.hash.match(/^#\/book\/([0-9a-f]{12})(?:\/([a-z]+))?$/)
  if (!m || m[1] !== props.id) return
  if (TABS.includes(m[2])) openTab(m[2])
  else if (m[2] === 'preview') previewOpen.value = true
}
let timer

const meta = computed(() => data.value?.meta)
const audit = computed(() => data.value?.audit)
const fix = computed(() => data.value?.fix)
const busy = computed(() => meta.value && BUSY.has(meta.value.status))
const autoCount = computed(() => audit.value?.issues.summary?.auto_fixable ?? 0)
const versions = computed(() => data.value?.versions || [])
const sum = computed(() => data.value?.summary)
const mode = ref('rebuild')
const open = ref({})
const viewOriginal = ref(false)
const shownIssues = computed(() => (fix.value && !viewOriginal.value ? fix.value.after : audit.value.issues))
// 已保存的决定还没进最新版本：最新版本不是重建，或它用的决定数与现在不同，或保存后还没重新生成
const pendingDecisions = computed(() => {
  const v = versions.value[0]
  if (!sum.value?.board || !sum.value.decisions.total && !fix.value?.decisions_changed) return false
  return !!fix.value?.decisions_changed || !v || v.mode !== 'rebuild' || v.decisions !== sum.value.decisions.total
})
function versionLabel(v) {
  if (v.mode !== 'rebuild') return '仅规范修复'
  const opts = v.options?.length ? ` · ${v.options.join('、')}` : ''
  if (!v.decisions) return `排版重建（程序默认${opts}）`
  return `排版重建 + ${v.decisions} 处确认` + (v.llm ? `（含大模型意见 ${v.llm} 处）` : '') + (opts ? `（${opts.slice(3)}）` : '')
}
const previewWant = ref('')
function preview(which) {
  previewWant.value = which
  previewOpen.value = true
}
function openTab(t) {
  tab.value = t
  viewOriginal.value = false
  window.scrollTo({ top: 0 })
}
function showOriginal() {
  viewOriginal.value = true
  tab.value = 'issues'
  window.scrollTo({ top: 0 })
}
// 顶栏的主按钮：确认板上有没保存或还没生成进书的决定时，就是「按确认结果重新生成」
const board = ref(null)
const boardDirty = computed(() => !!board.value?.unsaved)
const needRegen = computed(() => boardDirty.value || pendingDecisions.value)
function regenerate() {
  if (boardDirty.value) board.value.save()          // 先存决定，存完由确认板触发重建
  else runFix('rebuild', true)
}
const latestIssues = computed(() => (fix.value ? fix.value.after.total : audit.value?.issues.total))

async function load() {
  try {
    data.value = await api.book(props.id)
    error.value = ''
    if (!tab.value && data.value.audit) tab.value = data.value.fix?.rebuild ? 'board' : 'overview'
  } catch (e) { error.value = e.message }
  clearTimeout(timer)
  if (busy.value) timer = setTimeout(load, 1500)
}

async function runFix(mode, keepTab = false) {
  try {
    await api.fix(props.id, mode)
    if (!keepTab) tab.value = mode === 'rebuild' ? 'board' : 'changes'
    viewOriginal.value = false
    await load()
  } catch (e) { error.value = e.message }
}

async function remove() {
  if (!confirm(`删除《${meta.value.title || meta.value.filename}》的原件和所有处理结果？删除后无法恢复。`)) return
  try {
    await api.remove(props.id)
    location.hash = '#/'
  } catch (e) { error.value = `删除失败：${e.message}` }
}
const busyText = computed(() => {
  const st = meta.value?.status
  return st === 'fixing' ? '正在修复并重新校验，较大的书需要几十秒…'
    : st === 'thinking' ? (meta.value.message || '大模型分析中…')
    : st === 'converting' ? `正在把 ${meta.value.source_format?.toUpperCase()} 转换为 EPUB…` : '正在体检（含 epubcheck 校验）…'
})

const sevCount = (rep, s) => rep?.summary?.[s] || 0
const epcCount = (r) => (r?.available ? `${r.blocking} 个错误` : '未校验')
const PANE_TITLE = { board: '确认板', issues: '问题清单', changes: '修改记录', epubcheck: 'EPUBCheck 校验', rebuild: '重建详情' }

onMounted(async () => {
  window.addEventListener('hashchange', onHash)
  load()
  try {
    rules.value = Object.fromEntries((await api.rules()).map((r) => [r.id, r]))
  } catch { /* 规则名只用于显示 */ }
})
onUnmounted(() => { clearTimeout(timer); window.removeEventListener('hashchange', onHash) })
</script>

<template>
  <p v-if="error" class="notice error" role="alert">{{ error }}</p>
  <template v-if="meta">
    <header class="bookbar">
      <div class="top">
        <a href="#/" class="back" aria-label="返回书库" title="返回书库">
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M15 18l-6-6 6-6"/></svg>
        </a>
        <div class="tt">
          <div class="title-row"><h1 class="title" :title="meta.title || meta.filename">{{ meta.title || meta.filename }}</h1><StatusBadge :status="meta.status" /></div>
          <div class="muted small info" :title="meta.filename">
            {{ meta.author || '作者未知' }} · EPUB {{ meta.version || '?' }}<template v-if="meta.source_format">（由 {{ meta.source_format.toUpperCase() }} 转换）</template><template v-if="audit"> · {{ audit.book.documents }} 个正文文件 · {{ kb(meta.size) }}</template>
          </div>
        </div>
        <div v-if="audit" class="actions">
          <div class="gen" role="group" aria-label="生成新版本">
            <select v-model="mode" :disabled="busy" aria-label="生成方式">
              <option value="rebuild">排版重建</option>
              <option value="basic">仅规范修复</option>
            </select>
            <button :class="{ primary: !needRegen }" :disabled="busy" @click="runFix(mode)">生成</button>
          </div>
          <button v-if="needRegen" class="primary" :disabled="busy" @click="regenerate"
                  :title="boardDirty ? '保存确认板上的改动并重新生成' : '已保存的决定还没生成进书里'">按确认结果重新生成</button>
          <a v-if="versions.length" class="btn" :href="api.downloadUrl(id, 'v' + versions[0].n)" :title="`下载版本 ${versions[0].n}`" download>
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 4v11m0 0l-4.5-4.5M12 15l4.5-4.5M4 19h16"/></svg>下载最新</a>
          <button v-if="versions.length" :aria-pressed="previewOpen" :class="{ on: previewOpen }" @click="previewOpen = !previewOpen">预览</button>
          <button class="quiet danger-quiet" :disabled="busy" :aria-label="`删除《${meta.title || meta.filename}》`" title="删除这本书" @click="remove">删除</button>
        </div>
      </div>
      <div aria-live="polite">
        <p v-if="busy" class="row status"><span class="spinner" aria-hidden="true"></span>{{ busyText }}</p>
        <p v-else-if="meta.status === 'error'" class="notice error status" role="alert">{{ meta.message }}</p>
        <p v-else-if="meta.message" class="notice status">{{ meta.message }}</p>
      </div>
    </header>

    <div v-if="audit" class="workspace" :class="{ 'has-side': previewOpen && versions.length }">
      <nav class="sidenav" aria-label="这本书">
        <button :aria-current="tab === 'overview' ? 'page' : undefined" @click="openTab('overview')">概况</button>
        <button v-if="fix?.rebuild" :aria-current="tab === 'board' ? 'page' : undefined" @click="openTab('board')">
          确认板<span v-if="needRegen" class="dot" title="有决定还没生成进书里"><span class="sr-only">（有决定还没生成进书里）</span></span></button>
        <button :aria-current="tab === 'issues' ? 'page' : undefined" @click="openTab('issues')">问题清单<span class="count num" :title="fix ? `最新版本剩余问题（原书 ${audit.issues.total}）` : '原书的问题'">{{ latestIssues }}</span></button>
        <button v-if="fix" :aria-current="tab === 'changes' ? 'page' : undefined" @click="openTab('changes')">修改记录<span class="count num">{{ fix.changes.length }}</span></button>
        <div class="sep" aria-hidden="true">更多</div>
        <button :aria-current="tab === 'epubcheck' ? 'page' : undefined" @click="openTab('epubcheck')">epubcheck</button>
        <button v-if="fix?.rebuild" :aria-current="tab === 'rebuild' ? 'page' : undefined" @click="openTab('rebuild')">重建详情</button>
      </nav>

      <div class="main">
      <section v-show="tab === 'overview'" class="card steps" aria-label="概况">
        <!-- ① 体检 -->
        <div class="step done">
          <div class="num-dot" aria-hidden="true">1</div>
          <div class="body">
            <div class="step-head"><h2>体检</h2><span class="muted small">原书的问题</span></div>
            <div class="stats">
              <div class="stat"><span class="stat-v num" :class="{ bad: audit.epubcheck.blocking }">{{ audit.epubcheck.available ? audit.epubcheck.blocking : '—' }}</span><span class="stat-l">epubcheck 错误</span></div>
              <div class="stat"><span class="stat-v num">{{ audit.issues.total }}</span><span class="stat-l">本工具发现的问题<br><span class="faint">错误 {{ sevCount(audit.issues, 'error') }} · 警告 {{ sevCount(audit.issues, 'warning') }}</span></span></div>
              <div class="stat"><span class="stat-v num good">{{ autoCount }}</span><span class="stat-l">可自动修</span></div>
              <div v-if="fix" class="stat latest"><span class="stat-v num" :class="fix.after.total ? 'warn-text' : 'good'">{{ fix.after.total }}</span><span class="stat-l">最新版本（版本 {{ versions[0]?.n }}）剩余<br><span class="faint">错误 {{ sevCount(fix.after, 'error') }} · 警告 {{ sevCount(fix.after, 'warning') }}</span></span></div>
            </div>
            <div class="row small links">
              <button class="link" @click="showOriginal()">查看原书问题</button>
              <button v-if="fix" class="link" @click="openTab('issues')">查看最新版本剩余问题</button>
            </div>
          </div>
        </div>

        <!-- ② 生成 -->
        <div class="step" :class="{ done: versions.length }">
          <div class="num-dot" aria-hidden="true">2</div>
          <div class="body">
            <div class="step-head"><h2>生成</h2><span class="muted small">选一种方式，生成新的 EPUB；每次生成都会留一个版本</span></div>
            <fieldset class="choices">
              <legend class="sr-only">生成方式</legend>
              <label class="choice" :class="{ on: mode === 'rebuild' }">
                <span class="check"><input v-model="mode" type="radio" name="gen-mode" value="rebuild" /> <b>排版重建</b><span class="badge ok">推荐</span></span>
                <span class="muted small">识别标题、插图、注释、诗歌等，按规范重排，套用统一主题</span></label>
              <label class="choice" :class="{ on: mode === 'basic' }">
                <span class="check"><input v-model="mode" type="radio" name="gen-mode" value="basic" /> <b>仅规范修复</b></span>
                <span class="muted small">只修规范错误和伪排版，版面不动</span></label>
            </fieldset>
            <div class="row">
              <button class="primary" :disabled="busy" @click="runFix(mode)">
                <span v-if="meta.status === 'fixing'" class="spinner" aria-hidden="true"></span>{{ meta.status === 'fixing' ? '生成中…' : '生成' }}</button>
            </div>
            <RebuildOptions v-if="mode === 'rebuild' && data.options" :pid="id" :value="data.options" />
          </div>
        </div>

        <!-- ③ 确认 -->
        <div class="step" :class="{ done: sum?.board && !pendingDecisions, off: !sum?.board }">
          <div class="num-dot" aria-hidden="true">3</div>
          <div class="body">
            <div class="step-head"><h2>确认</h2><span class="muted small">检查程序的判断，可让大模型给意见；改动要「重新生成」才进书里</span></div>
            <div v-if="!sum?.board" class="small muted">做一次「排版重建」后，这里会列出程序的判断供你确认。</div>
            <template v-else>
              <div class="small num">
                段落样式 {{ sum.board.clusters }} 组 · 识别出的结构 {{ sum.board.structures }} 处 · 标题 {{ sum.board.heads }} 个 · 待定建议 {{ sum.board.suggestions }} 条
              </div>
              <div class="small num">
                大模型：<template v-if="sum.llm">已分析，{{ sum.llm.opinions }} 条意见<template v-if="sum.llm.cost != null">（约 {{ usd(sum.llm.cost) }}）</template></template>
                <template v-else>还没分析</template>
                · 你的决定 {{ sum.decisions.total }} 处<template v-if="sum.decisions.llm">（其中采纳大模型意见 {{ sum.decisions.llm }} 处）</template>
              </div>
              <div class="row">
                <button @click="openTab('board')">打开确认板</button>
                <template v-if="pendingDecisions">
                  <span class="badge warning">有决定还没生成进书里</span>
                  <button class="primary" :disabled="busy" @click="runFix('rebuild')">按确认结果重新生成</button>
                </template>
              </div>
            </template>
          </div>
        </div>

        <!-- ④ 下载 -->
        <div class="step" :class="{ done: versions.length, off: !versions.length }">
          <div class="num-dot" aria-hidden="true">4</div>
          <div class="body">
            <div class="step-head"><h2>下载</h2><span class="muted small">保留最近 5 个版本</span></div>
            <table class="versions"><tbody>
              <template v-for="(v, i) in versions" :key="v.n">
                <tr :class="{ latest: i === 0 }">
                  <td class="vn nowrap">版本 {{ v.n }}<span v-if="i === 0" class="badge ok">最新</span></td>
                  <td class="vlabel">{{ versionLabel(v) }}</td>
                  <td class="small muted nowrap num"><time :datetime="isoTime(v.created)">{{ when(v.created) }}</time></td>
                  <td class="small nowrap"><span :class="v.epubcheck ? 'bad' : 'good'">epubcheck {{ v.epubcheck ?? '—' }} 错</span>
                    · <span :class="v.text_ok ? 'good' : 'bad'">{{ v.text_ok ? '文字完整' : '文字有差异' }}</span></td>
                  <td class="act"><button class="link" :aria-expanded="!!open[v.n]" @click="open[v.n] = !open[v.n]">详情</button>
                    <button class="link" @click="preview('v' + v.n)">预览</button>
                    <a class="btn sm" :class="{ primary: i === 0 }" :href="api.downloadUrl(id, 'v' + v.n)" download :aria-label="`下载版本 ${v.n}`">下载</a></td>
                </tr>
                <tr v-if="open[v.n]" class="detail"><td></td><td colspan="4" class="small muted">
                  {{ v.mode === 'rebuild' ? `重建为 ${v.files} 个文件，注释 ${v.notes} 条；` : '' }}剩余问题 {{ v.issues }} 处；{{ v.text }}；{{ kb(v.size) }}
                  <template v-if="v.mode === 'rebuild'">；用了 {{ v.decisions }} 处确认板上的决定<template v-if="v.llm">，其中 {{ v.llm }} 处与大模型意见一致</template></template>
                </td></tr>
              </template>
              <tr class="orig">
                <td class="vn nowrap">原件</td>
                <td class="muted" colspan="3">{{ meta.source_format ? `上传的 ${meta.source_format.toUpperCase()}，转换为 EPUB，未做其他改动` : '上传的原书，未改动' }}</td>
                <td class="act"><button class="link" @click="preview('original')">预览</button>
                  <a v-if="meta.source_format" class="btn sm" :href="api.downloadUrl(id, 'source')" download>下载 {{ meta.source_format.toUpperCase() }}</a>
                  <a class="btn sm" :href="api.downloadUrl(id, 'original')" download aria-label="下载原件">下载{{ meta.source_format ? ' EPUB' : '' }}</a></td>
              </tr>
            </tbody></table>
          </div>
        </div>
      </section>

        <section class="card pane" v-if="fix?.rebuild" v-show="tab === 'board'" aria-labelledby="pane-board">
          <h2 id="pane-board" class="pane-title">{{ PANE_TITLE.board }}</h2>
          <ConfirmBoard ref="board" :pid="id" :busy="busy" :stamp="meta.updated" @rebuild="runFix('rebuild', true)" @started="load" />
        </section>
        <section class="card pane" v-show="tab === 'issues'" aria-labelledby="pane-issues">
          <div class="pane-head">
            <h2 id="pane-issues" class="pane-title">{{ PANE_TITLE.issues }}</h2>
            <div v-if="fix" class="seg" role="group" aria-label="看哪个版本">
              <button :aria-pressed="!viewOriginal" @click="viewOriginal = false">版本 {{ versions[0]?.n }}（最新）· 剩 {{ fix.after.total }} 条</button>
              <button :aria-pressed="viewOriginal" @click="viewOriginal = true">原书 · {{ audit.issues.total }} 条</button>
            </div>
          </div>
          <p class="muted small">{{ fix && !viewOriginal ? '最新版本里仍存在的问题' : '原书的问题' }}。有意保留的写法可以「忽略」（须写理由），之后生成会跳过它。</p>
          <p v-if="fix?.waivers_changed" class="notice warning">豁免已更改。下载的文件仍是按旧豁免修复的，重新点「仅规范修复」或「排版重建」后才生效。</p>
          <IssueReport :report="shownIssues" :pid="id" :busy="busy" @changed="load" />
        </section>
        <section class="card pane" v-if="fix" v-show="tab === 'changes'" aria-labelledby="pane-changes">
          <h2 id="pane-changes" class="pane-title">{{ PANE_TITLE.changes }}</h2>
          <ChangeLog :changes="fix.changes" :rules="rules" />
          <template v-if="!fix.text.equal">
            <h3 class="section-title">正文文字差异</h3>
            <div class="table-wrap"><table><tbody><tr v-for="(c, i) in fix.text.changes" :key="i">
              <td class="mono small nowrap">{{ c.file }}</td><td class="break">{{ c.before }}</td><td class="break">→ {{ c.after }}</td></tr></tbody></table></div>
          </template>
        </section>
        <section class="card pane" v-show="tab === 'epubcheck'" aria-labelledby="pane-epc">
          <div class="pane-head">
            <h2 id="pane-epc" class="pane-title">{{ PANE_TITLE.epubcheck }}</h2>
            <div v-if="fix" class="seg" role="group" aria-label="看哪个版本">
              <button :aria-pressed="!viewOriginal" @click="viewOriginal = false">版本 {{ versions[0]?.n }}（最新）· {{ epcCount(fix.epubcheck) }}</button>
              <button :aria-pressed="viewOriginal" @click="viewOriginal = true">原书 · {{ epcCount(audit.epubcheck) }}</button>
            </div>
          </div>
          <p class="muted small">{{ fix && !viewOriginal ? '最新版本' : '原书' }}的 EPUBCheck 官方校验结果。</p>
          <EpubcheckList :report="fix && !viewOriginal ? fix.epubcheck : audit.epubcheck" />
        </section>
        <section class="card pane" v-if="fix?.rebuild" v-show="tab === 'rebuild'" aria-labelledby="pane-rebuild">
          <h2 id="pane-rebuild" class="pane-title">{{ PANE_TITLE.rebuild }}</h2>
          <p class="muted small">程序识别出的内容类型，以及被删除的内容（书内目录页由导航取代，广告/引流内容、注释区小标题不再需要）。</p>
          <template v-if="fix.rebuild.structures?.length">
            <h3 class="section-title">按模板改写的结构</h3>
            <p class="muted small">A：原书已标明，只做结构转换；B：按规范的识别信号自动改写（04 各节「识别信号」）。</p>
            <table class="compact">
              <thead><tr><th>结构</th><th>置信</th><th class="num">数量</th></tr></thead>
              <tbody><tr v-for="(r, i) in fix.rebuild.structures" :key="i"><td>{{ r.name }}</td><td class="mono">{{ r.level }}</td><td class="num">{{ r.count }}</td></tr></tbody>
            </table>
          </template>
          <template v-if="fix.rebuild.suggestions?.length">
            <h3 class="section-title">建议（未自动修改，{{ fix.rebuild.suggestions_total }} 条）</h3>
            <p class="muted small">识别把握不够（C 级）或规范要求用户确认的地方，原样保留。</p>
            <table class="tagged"><tbody>
              <tr v-for="(s, i) in fix.rebuild.suggestions" :key="i"><td class="tag"><span class="badge">{{ s.name }}</span></td><td class="small break">{{ s.text }}</td></tr>
            </tbody></table>
          </template>
          <div class="split">
            <div>
              <h3 class="section-title">内容类型</h3>
              <table class="compact">
                <thead><tr><th>类型</th><th class="num">数量</th></tr></thead>
                <tbody><tr v-for="r in fix.rebuild.roles" :key="r.role"><td>{{ r.name }}</td><td class="num">{{ r.count }}</td></tr></tbody>
              </table>
            </div>
            <div class="grow">
              <h3 class="section-title">删除的内容（{{ fix.rebuild.removed_total }}）</h3>
              <p v-if="!fix.rebuild.removed.length" class="muted small">没有删除任何内容。</p>
              <table v-else class="tagged"><tbody>
                <tr v-for="(r, i) in fix.rebuild.removed" :key="i"><td class="tag"><span class="badge">{{ r.name }}</span></td><td class="small break">{{ r.text || '（空）' }}</td></tr>
              </tbody></table>
              <p v-if="fix.rebuild.removed_total > fix.rebuild.removed.length" class="muted small">仅显示前 {{ fix.rebuild.removed.length }} 条</p>
            </div>
          </div>
        </section>
      </div>

      <aside v-if="previewOpen && versions.length" class="side card" aria-label="预览">
        <div class="row sidehead">
          <h2 class="side-title">预览</h2><span class="spacer"></span>
          <button class="quiet icon-btn" aria-label="关闭预览" title="关闭预览" @click="previewOpen = false">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg></button>
        </div>
        <PreviewPanel :pid="id" :versions="versions" :want="previewWant" side />
      </aside>
    </div>
  </template>
  <div v-else-if="!error" class="empty loading"><span class="spinner" aria-hidden="true"></span>加载中…</div>
</template>

<style scoped>
/* ---- 顶栏：固定在页面顶部，主操作始终可见 ---- */
.bookbar { position: sticky; top: 0; z-index: 10; background: color-mix(in srgb, var(--bg) 88%, transparent);
  backdrop-filter: blur(10px); -webkit-backdrop-filter: blur(10px); border-bottom: 1px solid var(--border);
  margin: 0 -24px 20px; padding: 12px 24px; }
.top { display: flex; align-items: center; gap: 12px; }
.back { flex: none; display: grid; place-items: center; width: 34px; height: 34px; border-radius: var(--radius-sm);
  color: var(--muted); border: 1px solid var(--border); background: var(--surface); transition: background-color .15s, color .15s; }
.back:hover { color: var(--text); background: var(--bg-sunk); }
.tt { min-width: 0; flex: 1; }
.title-row { display: flex; align-items: center; gap: 10px; min-width: 0; }
.title { font-size: 21px; margin: 0; min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.info { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.actions { display: flex; align-items: center; gap: 8px; flex: none; }
.gen { display: inline-flex; }
.gen select { border-top-right-radius: 0; border-bottom-right-radius: 0; border-right: none; }
.gen button { border-top-left-radius: 0; border-bottom-left-radius: 0; }
button.on { background: var(--accent-weak); border-color: var(--accent); color: var(--accent); }
.danger-quiet { color: var(--muted); }
.danger-quiet:hover:not(:disabled) { color: var(--error); background: var(--error-weak); }
.status { margin: 10px 0 0; }
.loading { display: flex; align-items: center; justify-content: center; gap: 8px; }

/* ---- 工作区：左导航 | 主区 | 右侧预览 ---- */
.workspace { display: grid; grid-template-columns: 156px minmax(0, 1fr); gap: 24px; align-items: start; }
.workspace.has-side { grid-template-columns: 156px minmax(0, 1fr) auto; }
.sidenav { position: sticky; top: 96px; display: flex; flex-direction: column; gap: 2px; }
.sidenav button { justify-content: space-between; border-color: transparent; background: transparent; text-align: left; width: 100%;
  color: var(--muted); }
.sidenav button:hover:not(:disabled) { background: var(--surface); border-color: var(--border); color: var(--text); }
.sidenav button[aria-current="page"] { background: var(--surface); border-color: var(--border); color: var(--text); font-weight: 600;
  box-shadow: inset 3px 0 0 var(--accent); }
.sidenav button[aria-current="page"]:focus-visible { box-shadow: inset 3px 0 0 var(--accent), var(--ring); }
.sidenav .count { color: var(--faint); font-size: 12px; font-weight: 400; }
.sidenav .dot { width: 8px; height: 8px; border-radius: 50%; background: var(--warning); }
.sidenav .sep { margin: 14px 0 4px; padding-left: 14px; color: var(--faint); font-size: 12px; letter-spacing: .1em; }
.main > .card { margin-bottom: 20px; }
.pane-head { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; margin-bottom: 4px; }
.pane-title { font-size: 19px; margin: 0 0 8px; }
.pane-head .pane-title { margin: 0; flex: 1; }
.side { position: sticky; top: 96px; max-height: calc(100vh - 112px); overflow: auto; overscroll-behavior: contain; padding: 12px 16px; margin: 0;
  width: min-content; min-width: 320px; max-width: 60vw; }
.sidehead { margin-bottom: 6px; }
.side-title { font-size: 16px; margin: 0; }

/* ---- 概况（四步） ---- */
.steps { display: flex; flex-direction: column; padding-top: 8px; padding-bottom: 8px; }
.step { display: flex; gap: 16px; padding: 18px 0; border-top: 1px solid var(--border); }
.step:first-child { border-top: none; }
.step .num-dot { flex: none; width: 30px; height: 30px; border-radius: 50%; display: grid; place-items: center;
  font-weight: 700; font-family: var(--font-serif); background: var(--info-weak); color: var(--muted); }
.step.done .num-dot { background: var(--accent); color: var(--on-accent); }
.step.off { opacity: .55; }
.step .body { flex: 1; display: flex; flex-direction: column; gap: 10px; min-width: 0; }
.step-head { display: flex; align-items: baseline; gap: 10px; flex-wrap: wrap; }
.step-head h2 { margin: 0; font-size: 17px; }
.stats { display: flex; flex-wrap: wrap; gap: 10px; }
.stat { display: flex; align-items: center; gap: 12px; padding: 10px 14px; background: var(--bg-sunk); border-radius: var(--radius-sm); min-width: 150px; }
.stat.latest { background: var(--accent-weak); }
.stat-v { font-size: 24px; font-weight: 700; line-height: 1; }
.stat-l { font-size: 12.5px; color: var(--muted); line-height: 1.4; }
.faint { color: var(--faint); }
.links { gap: 16px; }
.choices { display: flex; flex-wrap: wrap; gap: 10px; }
.choice { flex: 1 1 260px; display: flex; flex-direction: column; gap: 4px; padding: 12px 14px; cursor: pointer;
  border: 1px solid var(--border); border-radius: var(--radius-sm); transition: border-color .15s, background-color .15s; }
.choice:hover { border-color: var(--faint); }
.choice.on { border-color: var(--accent); background: var(--accent-weak); }
.choice:focus-within { box-shadow: var(--ring); }
.choice .check { display: inline-flex; align-items: center; gap: 8px; }
.versions td { padding: 10px 8px; vertical-align: middle; }
.versions .vn { font-weight: 600; }
.versions .vn .badge { margin-left: 8px; }
.versions tr.detail td { border-bottom: none; padding-top: 0; }
.versions tr.orig td { border-bottom: none; }
.versions .act { text-align: right; white-space: nowrap; }
.versions .act > * + * { margin-left: 10px; }
.nowrap { white-space: nowrap; }

/* ---- 重建详情 ---- */
table.compact { width: auto; min-width: 240px; margin-bottom: 8px; }
.tagged .tag { width: 1%; white-space: nowrap; }
.split { display: flex; align-items: flex-start; gap: 32px; flex-wrap: wrap; }
.split .grow { flex: 1; min-width: 300px; }

/* ---- 窄屏：单栏，导航横排，预览放到内容上方；版本表各行折成卡片 ---- */
@media (max-width: 1100px) {
  .top { flex-wrap: wrap; }
  .tt { flex: 1 1 calc(100% - 50px); }
  .actions { flex-wrap: wrap; width: 100%; padding-left: 46px; }
}
@media (max-width: 1000px) {
  .workspace, .workspace.has-side { grid-template-columns: minmax(0, 1fr); }
  .sidenav { position: static; flex-direction: row; overflow-x: auto; gap: 4px; padding: 2px; scrollbar-width: none; }
  .sidenav button { width: auto; flex: none; gap: 6px; }
  .sidenav button[aria-current="page"] { box-shadow: inset 0 -2px 0 var(--accent); }
  .sidenav .sep { display: none; }
  .side { position: static; max-height: none; max-width: none; width: auto; order: -1; }
}
@media (max-width: 760px) {
  .bookbar { position: static; margin: 0 -14px 16px; padding: 12px 14px; }
  .actions { padding-left: 0; }
  .actions .gen { flex: 1 1 100%; }
  .actions .gen select { flex: 1; }
  .step { gap: 12px; }
  .stats { display: grid; grid-template-columns: 1fr 1fr; }
  .stat { min-width: 0; }
}
@media (max-width: 700px) {
  .versions, .versions tbody { display: block; }
  .versions tr { display: flex; flex-wrap: wrap; gap: 2px 10px; padding: 10px 0; border-bottom: 1px solid var(--border); }
  .versions td { border: none; padding: 0; }
  .versions .vlabel { width: 100%; }
  .versions tr.detail td:first-child { display: none; }
  .versions .act { width: 100%; text-align: left; margin-top: 6px; }
}
</style>
