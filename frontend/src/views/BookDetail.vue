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
// 确认板只看确认板本身在不在：版本删光、或只剩「仅规范修复」的版本时，上次重建的判断和已存的决定都还在
const hasBoard = computed(() => !!sum.value?.board)
// 各页有没有内容：删掉版本后当前页没内容了（如版本删光后的修改记录），回到概况
const tabOk = (t) => t === 'board' ? hasBoard.value : t === 'changes' ? !!fix.value : t === 'rebuild' ? !!fix.value?.rebuild : true
watch(data, () => { if (tab.value && !tabOk(tab.value)) tab.value = 'overview' })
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
  const opts = v.options?.length ? `；${v.options.join('、')}` : ''
  if (!v.decisions) return `排版重建，按程序默认${opts}`
  return `排版重建，用了 ${v.decisions} 处确认` + (v.llm ? `（含大模型意见 ${v.llm} 处）` : '') + opts
}
// 体检对比条：以原书的问题数为满格
const issueBar = (n) => {
  const base = audit.value?.issues.total || 0
  return base ? `${Math.max(n ? 2 : 0, Math.round((n / base) * 100))}%` : '0%'
}
// 题签：书名越长字越小，最长的折成两行（竖排时向左多一列）
const slipSize = computed(() => {
  const n = [...(meta.value?.title || meta.value?.filename || '')].length
  return n <= 6 ? 'l' : n <= 11 ? 'm' : 's'
})
// 左上角：有封面图就用书自己的封面；没有（如 TXT 转来的）才用题签，书衣颜色按书名在几种传统色里取
const cover = ref('loading')                     // loading | img | none
const BOOK_CLOTH = ['#263553', '#6f4a2e', '#2f5a4c', '#5b3a3f', '#1f3a5f', '#6b5a24']   // 磁青 赭石 松绿 栗壳 藏蓝 黄栌
const clothColor = computed(() => {
  let h = 0
  for (const ch of meta.value?.title || meta.value?.filename || '') h = (h * 31 + ch.codePointAt(0)) >>> 0
  return BOOK_CLOTH[h % BOOK_CLOTH.length]
})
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
    if (!tab.value && data.value.audit) tab.value = data.value.summary?.board ? 'board' : 'overview'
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
// 删掉一个版本；删的是最新版时，当前成品退回剩下的最新一版（原件不在版本里，删不了）
async function removeVersion(v, i) {
  const prev = versions.value[1]
  const what = i !== 0 ? '' : prev ? `\n这是最新版本，删掉后退回版本 ${prev.n}。` : '\n删掉后这本书就没有生成过的版本了，原件还在。'
  if (!confirm(`删除版本 ${v.n}？删除后无法恢复。${what}`)) return
  try {
    await api.removeVersion(props.id, v.n)
    delete open.value[v.n]
    await load()
  } catch (e) { error.value = `删除失败：${e.message}` }
}
const busyText = computed(() => {
  const st = meta.value?.status
  return st === 'fixing' ? (meta.value.message || '正在修复并重新校验，较大的书需要几十秒…')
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
  <div v-if="meta" class="desk" :class="{ 'has-side': previewOpen && versions.length }">
    <!-- ======== 左：这本书 ======== -->
    <aside class="bookside" aria-label="这本书">
      <a href="#/" class="back small">返回书库</a>
      <div class="bookcover" :class="'is-' + cover" :style="cover === 'none' ? { '--bookcover': clothColor } : null">
        <img v-if="cover !== 'none'" :src="`/api/books/${id}/cover`" alt="" decoding="async"
             @load="cover = 'img'" @error="cover = 'none'" />
        <div v-else class="slip" :class="'slip-' + slipSize" aria-hidden="true">
          <span class="slip-title">{{ meta.title || meta.filename }}</span>
        </div>
      </div>
      <h1 class="book-name book-text">{{ meta.title || meta.filename }}</h1>
      <div class="byline">
        <p class="author">{{ meta.author || '作者不详' }}</p>
        <StatusBadge :status="meta.status" />
      </div>
      <p class="facts small muted">
        EPUB {{ meta.version || '?' }}<template v-if="meta.source_format">，由 {{ meta.source_format.toUpperCase() }} 转换</template><br>
        <template v-if="audit">{{ audit.book.documents }} 个正文文件，</template>{{ kb(meta.size) }}
      </p>

      <div v-if="audit" class="actions">
        <button v-if="needRegen" class="primary wide" :disabled="busy" @click="regenerate"
                :title="boardDirty ? '保存确认板上的改动并重新生成' : '已保存的决定还没生成进书里'">按确认结果重新生成</button>
        <div class="btn-group wide" role="group" aria-label="生成新版本">
          <select v-model="mode" :disabled="busy" aria-label="生成方式">
            <option value="rebuild">排版重建</option>
            <option value="basic">仅规范修复</option>
          </select>
          <button :class="{ primary: !needRegen }" :disabled="busy" @click="runFix(mode)">生成</button>
        </div>
        <div v-if="versions.length" class="row pair">
          <a class="btn" :href="api.downloadUrl(id, 'v' + versions[0].n)" download :aria-label="`下载版本 ${versions[0].n}`">下载版本 {{ versions[0].n }}</a>
          <button :aria-pressed="previewOpen" :class="{ on: previewOpen }" @click="previewOpen = !previewOpen">预览</button>
        </div>
      </div>

      <nav v-if="audit" class="sidenav" aria-label="这本书的各部分">
        <button :aria-current="tab === 'overview' ? 'page' : undefined" @click="openTab('overview')">概况</button>
        <button v-if="hasBoard" :aria-current="tab === 'board' ? 'page' : undefined" @click="openTab('board')">
          <span>确认板<span v-if="needRegen" class="pending" title="有决定还没生成进书里"><span class="sr-only">（有决定还没生成进书里）</span></span></span></button>
        <button :aria-current="tab === 'issues' ? 'page' : undefined" @click="openTab('issues')">问题清单<span class="count num" :title="fix ? `最新版本剩余问题（原书 ${audit.issues.total}）` : '原书的问题'">{{ latestIssues }}</span></button>
        <button v-if="fix" :aria-current="tab === 'changes' ? 'page' : undefined" @click="openTab('changes')">修改记录<span class="count num">{{ fix.changes.length }}</span></button>
        <button :aria-current="tab === 'epubcheck' ? 'page' : undefined" @click="openTab('epubcheck')">EPUBCheck</button>
        <button v-if="fix?.rebuild" :aria-current="tab === 'rebuild' ? 'page' : undefined" @click="openTab('rebuild')">重建详情</button>
      </nav>
      <button class="link danger remove" :disabled="busy" @click="remove">删除这本书</button>
    </aside>

    <!-- ======== 中：工作区 ======== -->
    <div class="work">
      <div aria-live="polite">
        <p v-if="busy" class="status"><span class="spinner" aria-hidden="true"></span>{{ busyText }}</p>
        <p v-else-if="meta.status === 'error'" class="notice error status" role="alert">{{ meta.message }}</p>
        <p v-else-if="meta.message" class="notice status">{{ meta.message }}</p>
      </div>
      <p v-if="!audit && !busy" class="empty sheet">还没有体检结果。</p>

      <template v-if="audit">
      <section v-show="tab === 'overview'" class="sheet pane" aria-labelledby="pane-overview">
        <h2 id="pane-overview" class="sr-only">概况</h2>
        <ol class="steps">
          <li class="step">
            <h3>体检</h3>
            <div class="step-body">
              <div class="bars">
                <div class="bar-row">
                  <span class="bar-name">原书</span>
                  <span class="bar"><span class="bar-fill" :style="{ width: issueBar(audit.issues.total) }"></span></span>
                  <span class="bar-n num">{{ audit.issues.total }} 处</span>
                </div>
                <div v-if="fix" class="bar-row">
                  <span class="bar-name">版本 {{ versions[0]?.n }}</span>
                  <span class="bar"><span class="bar-fill" :style="{ width: issueBar(fix.after.total) }"></span></span>
                  <span class="bar-n num" :class="{ good: !fix.after.total }">{{ fix.after.total ? `${fix.after.total} 处` : '改净了' }}</span>
                </div>
              </div>
              <p class="small muted detail-line">
                原书：错误 {{ sevCount(audit.issues, 'error') }}，警告 {{ sevCount(audit.issues, 'warning') }}，能自动修的 {{ autoCount }} 处；EPUBCheck
                <span :class="{ bad: audit.epubcheck.blocking }">{{ audit.epubcheck.available ? `${audit.epubcheck.blocking} 个错误` : '没有校验' }}</span>。
                <template v-if="fix">版本 {{ versions[0]?.n }}：错误 {{ sevCount(fix.after, 'error') }}，警告 {{ sevCount(fix.after, 'warning') }}。</template>
              </p>
              <div class="row links">
                <button class="link" @click="showOriginal()">看原书的问题</button>
                <button v-if="fix" class="link" @click="openTab('issues')">看版本 {{ versions[0]?.n }} 还剩的问题</button>
              </div>
            </div>
          </li>

          <li class="step">
            <h3>生成</h3>
            <div class="step-body">
              <fieldset class="choices">
                <legend class="sr-only">生成方式</legend>
                <label class="choice">
                  <input v-model="mode" type="radio" name="gen-mode" value="rebuild" />
                  <span><b>排版重建</b><span class="tag cover">推荐</span><br>
                    <span class="muted small">认出标题、插图、注释、诗歌这些，按规范重排，换上统一的版式</span></span></label>
                <label class="choice">
                  <input v-model="mode" type="radio" name="gen-mode" value="basic" />
                  <span><b>仅规范修复</b><br><span class="muted small">只修规范错误和伪排版，版面保持原样</span></span></label>
              </fieldset>
              <div class="row">
                <button class="primary" :disabled="busy" @click="runFix(mode)">
                  <span v-if="meta.status === 'fixing'" class="spinner" aria-hidden="true"></span>{{ meta.status === 'fixing' ? '生成中…' : (mode === 'rebuild' ? '生成排版重建版' : '生成规范修复版') }}</button>
                <span class="faint small">每次生成都另存一个版本</span>
              </div>
              <RebuildOptions v-if="mode === 'rebuild' && data.options" :pid="id" :value="data.options" />
            </div>
          </li>

          <li class="step" :class="{ off: !sum?.board }">
            <h3>确认</h3>
            <div class="step-body">
              <p v-if="!sum?.board" class="muted">做过一次排版重建后，程序的判断会列在确认板上，等你过目。</p>
              <template v-else>
                <p class="confirm-line">
                  程序认出 <b class="num">{{ sum.board.clusters }}</b> 组段落样式、<b class="num">{{ sum.board.heads }}</b> 个标题、<b class="num">{{ sum.board.structures }}</b> 处特殊结构，另有 <b class="num">{{ sum.board.suggestions }}</b> 条拿不准的建议。
                  <template v-if="sum.decisions.total">你改了 <b class="num">{{ sum.decisions.total }}</b> 处<template v-if="sum.decisions.llm">，其中 {{ sum.decisions.llm }} 处采纳了大模型的意见</template>。</template>
                  <template v-else>你还没改过。</template>
                </p>
                <p class="small muted">大模型：<template v-if="sum.llm">看过了，给了 {{ sum.llm.opinions }} 条意见<template v-if="sum.llm.cost != null">，约 {{ usd(sum.llm.cost) }}</template>。</template><template v-else>还没请它看。</template></p>
                <div class="row">
                  <button @click="openTab('board')">打开确认板</button>
                  <template v-if="pendingDecisions">
                    <span class="tag huang">有决定还没生成进书里</span>
                    <button class="primary" :disabled="busy" @click="runFix('rebuild')">按确认结果重新生成</button>
                  </template>
                </div>
              </template>
            </div>
          </li>

          <li class="step" :class="{ off: !versions.length }">
            <h3>下载</h3>
            <div class="step-body">
              <p class="faint small">留最近 5 个版本。</p>
              <table class="versions"><tbody>
                <template v-for="(v, i) in versions" :key="v.n">
                  <tr :class="{ latest: i === 0 }">
                    <td class="vn nowrap">版本 {{ v.n }}</td>
                    <td class="vlabel">{{ versionLabel(v) }}<br>
                      <span class="small"><span :class="v.epubcheck ? 'bad' : 'good'">EPUBCheck {{ v.epubcheck ?? '—' }} 个错误</span>，<span :class="v.text_ok ? 'good' : 'bad'">{{ v.text_ok ? '文字完整' : '文字有出入' }}</span></span></td>
                    <td class="small muted nowrap num"><time :datetime="isoTime(v.created)">{{ when(v.created) }}</time></td>
                    <td class="act"><button class="link" :aria-expanded="!!open[v.n]" @click="open[v.n] = !open[v.n]">详情</button>
                      <button class="link" @click="preview('v' + v.n)">预览</button>
                      <button class="link" :disabled="busy" :aria-label="`删除版本 ${v.n}`" @click="removeVersion(v, i)">删除</button>
                      <a class="btn sm" :class="{ primary: i === 0 }" :href="api.downloadUrl(id, 'v' + v.n)" download :aria-label="`下载版本 ${v.n}`">下载</a></td>
                  </tr>
                  <tr v-if="open[v.n]" class="detail"><td></td><td colspan="3" class="small muted">
                    {{ v.mode === 'rebuild' ? `重建成 ${v.files} 个文件，注释 ${v.notes} 条；` : '' }}剩 {{ v.issues }} 处问题；{{ v.text }}；{{ kb(v.size) }}<template v-if="v.mode === 'rebuild'">；用了确认板上 {{ v.decisions }} 处决定<template v-if="v.llm">，其中 {{ v.llm }} 处与大模型意见一致</template></template>。
                  </td></tr>
                </template>
                <tr class="orig">
                  <td class="vn nowrap">原件</td>
                  <td class="muted" colspan="2">{{ meta.source_format ? `上传的 ${meta.source_format.toUpperCase()} 转成的 EPUB，没做别的改动` : '上传的原书，没有改动' }}</td>
                  <td class="act"><button class="link" @click="preview('original')">预览</button>
                    <a v-if="meta.source_format" class="btn sm" :href="api.downloadUrl(id, 'source')" download>下载 {{ meta.source_format.toUpperCase() }}</a>
                    <a class="btn sm" :href="api.downloadUrl(id, 'original')" download aria-label="下载原件">下载{{ meta.source_format ? ' EPUB' : '' }}</a></td>
                </tr>
              </tbody></table>
            </div>
          </li>
        </ol>
      </section>

      <section class="sheet pane" v-if="hasBoard" v-show="tab === 'board'" aria-labelledby="pane-board">
        <h2 id="pane-board" class="pane-title">确认板</h2>
        <ConfirmBoard ref="board" :pid="id" :busy="busy" :stamp="meta.updated" @rebuild="runFix('rebuild', true)" @started="load" />
      </section>
      <section class="sheet pane" v-show="tab === 'issues'" aria-labelledby="pane-issues">
        <div class="pane-head">
          <h2 id="pane-issues" class="pane-title">问题清单</h2>
          <div v-if="fix" class="seg" role="group" aria-label="看哪一份">
            <button :aria-pressed="!viewOriginal" @click="viewOriginal = false">版本 {{ versions[0]?.n }}，剩 {{ fix.after.total }} 处</button>
            <button :aria-pressed="viewOriginal" @click="viewOriginal = true">原书，{{ audit.issues.total }} 处</button>
          </div>
        </div>
        <p class="pane-sub">{{ fix && !viewOriginal ? '最新版本里还在的问题。' : '原书里的问题。' }}有意保留的写法可以忽略（要写理由），之后生成会跳过它。</p>
        <p v-if="fix?.waivers_changed" class="notice warning">忽略的设置改了，但现在能下载的版本还是按旧设置修的。重新生成一次才会生效。</p>
        <IssueReport :report="shownIssues" :pid="id" :busy="busy" @changed="load" />
      </section>
      <section class="sheet pane" v-if="fix" v-show="tab === 'changes'" aria-labelledby="pane-changes">
        <h2 id="pane-changes" class="pane-title">修改记录</h2>
        <p class="pane-sub">最新版本里，程序按规则自动改了哪些地方。</p>
        <p v-if="fix.legacy" class="notice">版本 {{ versions[0]?.n }} 是旧版软件生成的，没存当时的修改记录。这里列的是之后删掉的那个版本的，仅供参考；重新生成一次就准了。</p>
        <ChangeLog :changes="fix.changes" :rules="rules" />
        <template v-if="!fix.text.equal">
          <h3 class="section-title">正文文字有出入的地方</h3>
          <div class="table-wrap"><table><tbody><tr v-for="(c, i) in fix.text.changes" :key="i">
            <td class="mono small nowrap">{{ c.file }}</td><td class="break book-text">{{ c.before }}</td><td class="break book-text"><span class="faint">改为</span> {{ c.after }}</td></tr></tbody></table></div>
        </template>
      </section>
      <section class="sheet pane" v-show="tab === 'epubcheck'" aria-labelledby="pane-epc">
        <div class="pane-head">
          <h2 id="pane-epc" class="pane-title">EPUBCheck</h2>
          <div v-if="fix" class="seg" role="group" aria-label="看哪一份">
            <button :aria-pressed="!viewOriginal" @click="viewOriginal = false">版本 {{ versions[0]?.n }}，{{ epcCount(fix.epubcheck) }}</button>
            <button :aria-pressed="viewOriginal" @click="viewOriginal = true">原书，{{ epcCount(audit.epubcheck) }}</button>
          </div>
        </div>
        <p class="pane-sub">{{ fix && !viewOriginal ? '最新版本' : '原书' }}的 EPUBCheck 官方校验结果。</p>
        <EpubcheckList :report="fix && !viewOriginal ? fix.epubcheck : audit.epubcheck" />
      </section>
      <section class="sheet pane" v-if="fix?.rebuild" v-show="tab === 'rebuild'" aria-labelledby="pane-rebuild">
        <h2 id="pane-rebuild" class="pane-title">重建详情</h2>
        <p class="pane-sub">程序认出的内容类型，和重建时删掉的内容。书里的目录页由阅读器导航代替，广告、引流和注释区的小标题也不再需要。</p>
        <p v-if="fix.legacy" class="notice">版本 {{ versions[0]?.n }} 是旧版软件生成的，没存当时的重建详情。这里是之后删掉的那个版本的，仅供参考；重新生成一次就准了。</p>
        <template v-if="fix.rebuild.structures?.length">
          <h3 class="section-title">按模板改写的结构</h3>
          <p class="small muted">A 级：原书已标明，只换结构；B 级：按规范里的识别信号自动改写。</p>
          <table class="compact">
            <thead><tr><th>结构</th><th>把握</th><th class="num">数量</th></tr></thead>
            <tbody><tr v-for="(r, i) in fix.rebuild.structures" :key="i"><td>{{ r.name }}</td><td>{{ r.level }} 级</td><td class="num">{{ r.count }}</td></tr></tbody>
          </table>
        </template>
        <template v-if="fix.rebuild.suggestions?.length">
          <h3 class="section-title">没有自动改的建议（{{ fix.rebuild.suggestions_total }} 条）</h3>
          <p class="small muted">把握不够（C 级），或规范要求你来定的地方，原样保留。</p>
          <table class="tagged"><tbody>
            <tr v-for="(s, i) in fix.rebuild.suggestions" :key="i"><td class="tagcol"><span class="tag">{{ s.name }}</span></td><td class="small break">{{ s.text }}</td></tr>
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
            <h3 class="section-title">删掉的内容（{{ fix.rebuild.removed_total }}）</h3>
            <p v-if="!fix.rebuild.removed.length" class="muted small">什么也没删。</p>
            <table v-else class="tagged"><tbody>
              <tr v-for="(r, i) in fix.rebuild.removed" :key="i"><td class="tagcol"><span class="tag zhu">{{ r.name }}</span></td><td class="small break book-text removed">{{ r.text || '（空）' }}</td></tr>
            </tbody></table>
            <p v-if="fix.rebuild.removed_total > fix.rebuild.removed.length" class="faint small">只列了前 {{ fix.rebuild.removed.length }} 条</p>
          </div>
        </div>
      </section>
      </template>
    </div>

    <!-- ======== 右：预览 ======== -->
    <aside v-if="previewOpen && versions.length" class="side sheet" aria-labelledby="side-title">
      <div class="row sidehead">
        <h2 id="side-title" class="side-title">预览</h2><span class="spacer"></span>
        <button class="quiet icon-btn" aria-label="关闭预览" title="关闭预览" @click="previewOpen = false">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg></button>
      </div>
      <PreviewPanel :pid="id" :versions="versions" :want="previewWant" side />
    </aside>
  </div>
  <div v-else-if="!error" class="empty loading"><span class="spinner" aria-hidden="true"></span>正在打开…</div>
</template>

<style scoped>
/* ---- 三栏：书 | 工作区 | 预览 ---- */
.desk { display: grid; grid-template-columns: 216px minmax(0, 1fr); gap: 32px; align-items: start; }
.desk.has-side { grid-template-columns: 216px minmax(0, 1fr) auto; }

/* ---- 左：封面与题签（这一页唯一用力的地方） ---- */
.bookside { position: sticky; top: 20px; display: flex; flex-direction: column; gap: 14px; }
.back { color: var(--ink-2); text-decoration: none; align-self: flex-start; }
.back::before { content: "‹ "; }
.back:hover { color: var(--ink); }
.bookcover { position: relative; border-radius: 2px 4px 4px 2px; overflow: hidden; }
/* 封面图：按原比例铺满宽度，太长的截到 320px；细边框免得白封面化进纸里 */
.bookcover.is-loading { aspect-ratio: 2 / 3; max-height: 320px; background: var(--sheet-2); }
.bookcover img { display: block; width: 100%; height: auto; max-height: 320px; object-fit: cover; object-position: top; }
.bookcover.is-img { box-shadow: 0 0 0 1px rgb(0 0 0 / .08), 0 6px 18px rgb(19 25 37 / .18); }
.bookcover.is-loading img { position: absolute; inset: 0; opacity: 0; }
/* 没有封面图：书衣 + 题签 */
.bookcover.is-none { height: 264px; padding: 18px 0 0 18px; background: var(--bookcover);
  box-shadow: inset 7px 0 0 rgb(0 0 0 / .18); display: flex; align-items: flex-start; }
.book-name { font-size: var(--t2); font-weight: 700; line-height: 1.3; margin: 4px 0 -6px; overflow-wrap: anywhere; }
.slip { background: var(--slip); padding: 14px 9px; height: 198px; overflow: hidden;
  box-shadow: inset 0 0 0 3px var(--slip), inset 0 0 0 4px color-mix(in srgb, var(--bookcover) 55%, transparent); }
.slip-title { display: block; writing-mode: vertical-rl; font-family: var(--serif); font-weight: 700; color: #1e2228; line-height: 1.25;
  letter-spacing: .12em; max-height: 170px; overflow: hidden; text-orientation: upright; }
.slip-l .slip-title { font-size: 25px; }
.slip-m .slip-title { font-size: 18px; }
.slip-s .slip-title { font-size: 15px; letter-spacing: .06em; }
.byline { display: flex; align-items: baseline; justify-content: space-between; gap: 8px; }
.author { margin: 0; font-family: var(--serif); font-size: var(--t1); }
.facts { margin: -8px 0 0; line-height: 1.6; }
.actions { display: flex; flex-direction: column; gap: 8px; }
.wide { width: 100%; }
.btn-group select { flex: 1; min-width: 0; }
.pair { gap: 8px; flex-wrap: nowrap; }
.pair > * { flex: 1; }
button.on { background: var(--cover-wash); border-color: var(--cover); color: var(--cover); }
.sidenav { display: flex; flex-direction: column; border-top: 1px solid var(--rule); padding-top: 10px; }
.sidenav button { justify-content: space-between; border: none; background: transparent; color: var(--ink-2); padding: 6px 10px;
  min-height: 32px; border-radius: 0; border-left: 2px solid transparent; }
.sidenav button:hover:not(:disabled) { color: var(--ink); background: transparent; }
.sidenav button[aria-current="page"] { color: var(--ink); font-weight: 600; border-left-color: var(--cover); }
.count { color: var(--ink-3); font-size: var(--t-1); font-weight: 400; }
.pending { display: inline-block; width: 7px; height: 7px; border-radius: 50%; background: var(--huang); margin-left: 6px; vertical-align: 2px; }
.remove { align-self: flex-start; margin-top: 4px; }

/* ---- 中 ---- */
.work { min-width: 0; display: flex; flex-direction: column; gap: 16px; }
.work:focus { outline: none; }
.status { margin: 0; display: flex; align-items: center; gap: 8px; color: var(--cover); }
.pane-head { display: flex; align-items: center; gap: 16px; flex-wrap: wrap; margin-bottom: 4px; }
.pane-head .pane-title { flex: 1; margin: 0; }
.loading { display: flex; align-items: center; justify-content: center; gap: 8px; }

/* 概况：四步是真的先后顺序，所以编号 */
.steps { list-style: none; margin: 0; padding: 0; counter-reset: step; }
.step { counter-increment: step; display: grid; grid-template-columns: 34px 5.5em minmax(0, 1fr); gap: 4px 12px;
  padding: 22px 0; border-top: 1px solid var(--rule); }
.step:first-child { border-top: none; padding-top: 4px; }
.step:last-child { padding-bottom: 0; }
.step::before { content: counter(step); font-family: var(--serif); font-size: var(--t2); line-height: 1.1; color: var(--ink-3); }
.step h3 { font-size: var(--t1); line-height: 1.4; }
.step-body { min-width: 0; display: flex; flex-direction: column; gap: 12px; }
.step-body p { margin: 0; }
.step.off { color: var(--ink-3); }

.bars { display: flex; flex-direction: column; gap: 8px; max-width: 560px; }
.bar-row { display: grid; grid-template-columns: 4.5em minmax(0, 1fr) 5em; align-items: center; gap: 12px; }
.bar-name { color: var(--ink-2); }
.bar { height: 10px; background: var(--sheet-2); border-radius: 1px; overflow: hidden; }
.bar-fill { display: block; height: 100%; background: var(--zhu); transition: width .4s ease; }
.bar-n { font-weight: 600; text-align: right; }
.detail-line { max-width: 60em; }
.links { gap: 18px; }
.confirm-line { max-width: 46em; }

.choices { display: flex; flex-direction: column; gap: 10px; }
.choice { display: flex; align-items: flex-start; gap: 10px; cursor: pointer; }
.choice input { margin-top: 4px; }
.choice .tag { margin-left: 8px; vertical-align: 1px; }

.versions td { padding: 10px 8px; vertical-align: top; }
.versions td:first-child { padding-left: 0; }
.versions .vn { font-weight: 600; width: 1%; }
.versions tr.latest .vn { color: var(--cover); }
.versions tr.detail td { border-bottom: none; padding-top: 0; }
.versions tr.orig td { border-bottom: none; vertical-align: middle; }
.versions .act { text-align: right; white-space: nowrap; width: 1%; padding-right: 0; }
.versions .act > * + * { margin-left: 10px; }

table.compact { width: auto; min-width: 240px; }
.tagged .tagcol { width: 1%; white-space: nowrap; }
.removed { text-decoration: line-through; text-decoration-color: var(--zhu); color: var(--ink-2); }
.split { display: flex; align-items: flex-start; gap: 40px; flex-wrap: wrap; }
.split .grow { flex: 1; min-width: 300px; }

/* ---- 右：预览 ---- */
.side { position: sticky; top: 20px; max-height: calc(100vh - 40px); overflow: auto; overscroll-behavior: contain; padding: 14px 18px;
  width: min-content; min-width: 320px; max-width: 60vw; }
.sidehead { margin-bottom: 6px; }
.side-title { font-size: var(--t1); }

/* ---- 窄屏：封面缩小放左上，书名等放右边；导航横排 ---- */
@media (max-width: 1000px) {
  .desk, .desk.has-side { grid-template-columns: minmax(0, 1fr); gap: 20px; }
  .bookside { position: static; display: grid; grid-template-columns: 112px minmax(0, 1fr); gap: 8px 16px; }
  .back { grid-column: 1 / -1; }
  .bookcover { grid-row: span 4; align-self: start; }
  .bookcover img { max-height: 170px; }
  .bookcover.is-none { height: 150px; padding: 10px 0 0 10px; }
  .book-name { font-size: var(--t1); margin: 0; }
  .slip { height: 128px; padding: 8px 5px; }
  .slip-title { max-height: 112px; }
  .slip-l .slip-title { font-size: 15px; } .slip-m .slip-title { font-size: 12px; } .slip-s .slip-title { font-size: 11px; }
  .remove { justify-self: start; }
  .facts { margin: 0; }
  .actions, .sidenav, .remove { grid-column: 1 / -1; }
  .actions { flex-direction: row; flex-wrap: wrap; }
  .actions .btn-group { flex: 1 1 260px; width: auto; }
  .actions .pair { flex: 1 1 200px; }
  .sidenav { flex-direction: row; overflow-x: auto; border-top: none; border-bottom: 1px solid var(--rule); padding: 0; scrollbar-width: none; }
  .sidenav button { flex: none; gap: 6px; border-left: none; border-bottom: 2px solid transparent; margin-bottom: -1px; }
  .sidenav button[aria-current="page"] { border-bottom-color: var(--cover); }
  .side { position: static; max-height: none; max-width: none; width: auto; order: -1; }
}
@media (max-width: 640px) {
  .step { grid-template-columns: 26px minmax(0, 1fr); }
  .step h3 { grid-column: 2; }
  .step-body { grid-column: 1 / -1; }
  .bar-row { grid-template-columns: 4em minmax(0, 1fr) 4.5em; }
  .versions, .versions tbody { display: block; }
  .versions tr { display: flex; flex-wrap: wrap; gap: 2px 10px; padding: 10px 0; border-bottom: 1px solid var(--rule); }
  .versions td { border: none; padding: 0; width: auto !important; }
  .versions .vlabel { width: 100% !important; }
  .versions tr.detail td:first-child { display: none; }
  .versions .act { width: 100% !important; text-align: left; margin-top: 6px; }
}
</style>
