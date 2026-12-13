<script setup>
// 一个预览框：选版本、选章节，像阅读器一样渲染包里的真实文件。外观（屏宽、日夜、字号）由父组件统一给。
import { ref, watch, computed } from 'vue'
import { api } from '../api.js'

const props = defineProps({
  pid: { type: String, default: '' },                // 项目：pid + 版本
  rid: { type: String, default: '' },                // 独立阅读器里的书：给了 rid 就不看 pid/版本
  options: { type: Array, default: () => [] },       // [{ value: 'v3', label: '版本 3 …' }, …]；空则不显示选版本
  modelValue: { type: String, default: '' },         // 当前版本
  width: { type: Number, default: 375 },
  height: { type: Number, default: 667 },
  theme: { type: String, default: 'day' },
  fontScale: { type: Number, default: 100 },
  start: { type: Number, default: 0 },          // 初始章节序号
})
const emit = defineEmits(['update:modelValue'])

const spine = ref([])
const idx = ref(props.start)
const error = ref('')
const frame = ref(null)
const current = ref('')          // 预览框里实际打开的包内路径（点书里的链接后会变）

const base = computed(() => props.rid ? `/api/reader/${props.rid}/view/` : `/api/books/${props.pid}/view/${props.modelValue}/`)
const src = computed(() => spine.value[idx.value] ? base.value + encodePath(spine.value[idx.value].path) : 'about:blank')
const encodePath = (p) => p.split('/').map(encodeURIComponent).join('/')

async function loadSpine() {
  error.value = ''
  try {
    const keep = spine.value[idx.value]?.title
    spine.value = props.rid ? await api.readerSpine(props.rid) : await api.spine(props.pid, props.modelValue)
    // 换版本时尽量停在同名章节
    const i = keep ? spine.value.findIndex((s) => s.title === keep) : -1
    idx.value = i >= 0 ? i : Math.min(idx.value, Math.max(0, spine.value.length - 1))
  } catch (e) { spine.value = []; error.value = e.message }
}
watch(() => [props.modelValue, props.rid], loadSpine, { immediate: true })

// 模拟阅读器：页边距、强制改色（夜间、护眼）、字号缩放
// 护眼只换底色和正文色，书里的强调色（.accent，如咒语的红字）保留；夜间全部强制改色
const THEMES = {
  day: '',
  night: `html, body { background: #121212 !important; }
    body, body *:not(img):not(svg):not(image) { color: #dcdcdc !important; background-color: transparent !important; border-color: #555 !important; }
    a, a * { color: #8ab4f8 !important; }`,
  sepia: `html, body { background: #f4ecd8 !important; }
    body, body *:not(img):not(svg):not(image):not(.accent):not(.accent *) { color: #5b4636 !important; background-color: transparent !important; }`,
}
function inject() {
  const doc = frame.value?.contentDocument
  if (!doc || !doc.documentElement) return
  const pathname = frame.value.contentWindow.location.pathname || ''
  const path = pathname.startsWith(base.value) ? decodeURIComponent(pathname.slice(base.value.length)) : ''
  current.value = path
  const i = spine.value.findIndex((s) => s.path === path)
  if (i >= 0 && i !== idx.value) idx.value = i
  let st = doc.getElementById('__preview__')
  if (!st) {
    st = doc.createElementNS('http://www.w3.org/1999/xhtml', 'style')
    st.id = '__preview__'
    ;(doc.head || doc.documentElement).appendChild(st)
  }
  st.textContent = `html { font-size: ${props.fontScale}% !important; padding: 12px 16px; box-sizing: border-box; }
    ${THEMES[props.theme] || ''}`
}
watch(() => [props.theme, props.fontScale], inject)

const prev = () => { if (idx.value > 0) idx.value-- }
const next = () => { if (idx.value < spine.value.length - 1) idx.value++ }

// 章节下拉框按书的目录层级显示：下面还有章的条目（部、卷）用【】，下一级缩进一格
const hasChildren = (i) => (spine.value[i + 1]?.depth ?? 0) > (spine.value[i]?.depth ?? 0)
const label = (s, i) => '　'.repeat(s.depth || 0) + (hasChildren(i) ? `【${s.title}】` : s.title)
const crumb = computed(() => {           // 阅读框上方：所在的部 › 当前章
  const s = spine.value[idx.value]
  return s && s.part ? `${s.part} › ${s.title}` : ''
})
</script>

<template>
  <div class="pane">
    <div v-if="options.length" class="row bar">
      <select class="sm version" :value="modelValue" aria-label="预览哪个版本" @change="emit('update:modelValue', $event.target.value)">
        <option v-for="o in options" :key="o.value" :value="o.value">{{ o.label }}</option>
      </select>
    </div>
    <div class="row bar">
      <button class="sm icon-btn" :disabled="idx === 0" aria-label="上一章" title="上一章" @click="prev">‹</button>
      <select v-model.number="idx" class="chapter sm" aria-label="章节">
        <option v-for="(s, i) in spine" :key="s.path" :value="i">{{ i + 1 }}. {{ label(s, i) }}</option>
      </select>
      <button class="sm icon-btn" :disabled="idx >= spine.length - 1" aria-label="下一章" title="下一章" @click="next">›</button>
    </div>
    <div v-if="crumb" class="small muted crumb">{{ crumb }}</div>
    <p v-if="error" class="notice error small" role="alert">{{ error }}</p>
    <div class="screen" :class="theme" :style="{ width: width ? width + 'px' : '100%', height: height + 'px' }">
      <iframe ref="frame" :src="src" sandbox="allow-same-origin" :title="`预览：${spine[idx]?.title || ''}`" @load="inject"></iframe>
    </div>
    <div class="muted small mono path">{{ current }}</div>
  </div>
</template>

<style scoped>
.pane { display: flex; flex-direction: column; gap: 6px; min-width: 0; }
.bar { gap: 6px; }
.bar select { max-width: 100%; }
.chapter { flex: 1; min-width: 0; }
.screen { border: 10px solid #26282b; border-radius: 20px; background: #fff; overflow: hidden; max-width: 100%;
  box-shadow: 0 0 0 1px rgb(0 0 0 / .2), 0 8px 24px rgb(0 0 0 / .12); }
.version { align-self: flex-start; }
.screen.night { background: #121212; }
.screen.sepia { background: #f4ecd8; }
iframe { width: 100%; height: 100%; border: 0; display: block; }
.path, .crumb { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
</style>
