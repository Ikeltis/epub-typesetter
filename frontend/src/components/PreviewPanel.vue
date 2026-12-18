<script setup>
// 实时预览：屏宽、日夜、字号统一设置；可并排对比两个版本（默认左原件、右最新版本）。
import { ref, computed, watch, onMounted, onUnmounted } from 'vue'
import PreviewPane from './PreviewPane.vue'

const props = defineProps({
  pid: { type: String, default: '' },
  rid: { type: String, default: '' },                // 独立阅读器：只看这一本，没有版本、不并排对比
  versions: { type: Array, default: () => [] },
  want: { type: String, default: '' },              // 外部指定要看的版本（下载列表里点「预览」）
  side: Boolean,                                     // 放在工作区右侧：高度随窗口，「桌面」宽度收窄，说明收进提示
})

const DEVICES = { phone: [375, 667, '手机'], tablet: [768, 1024, '平板'], desktop: [0, 800, '桌面'] }
// 设置记在浏览器里；地址栏 ?device=&theme=&font=&compare=1&chapter= 可覆盖（便于分享、收藏某个预览）
const saved = JSON.parse(localStorage.getItem('preview') || '{}')
const q = new URLSearchParams(location.search)
const device = ref(q.get('device') || saved.device || 'phone')
const theme = ref(q.get('theme') || saved.theme || 'day')
const fontScale = ref(Number(q.get('font') || saved.fontScale || 100))
const compare = ref(q.has('compare') ? q.get('compare') === '1' : !!saved.compare)
const startChapter = Number(q.get('chapter') || 0)
watch([device, theme, fontScale, compare], () => localStorage.setItem('preview', JSON.stringify(
  { device: device.value, theme: theme.value, fontScale: fontScale.value, compare: compare.value })))

const options = computed(() => [
  ...props.versions.map((v, i) => ({ value: 'v' + v.n, label: `版本 ${v.n}${i === 0 ? '（最新）' : ''}` })),
  { value: 'original', label: '原件' },
])
const right = ref(props.want || (props.versions[0] ? 'v' + props.versions[0].n : 'original'))
const left = ref('original')
watch(() => props.want, (w) => { if (w) right.value = w })
watch(() => props.versions[0]?.n, (n, old) => { if (n && right.value === (old ? 'v' + old : 'original')) right.value = 'v' + n })
// 正在看的版本被删了：改看最新版本（没有就看原件）
watch(options, (opts) => {
  const ok = (v) => opts.some((o) => o.value === v)
  if (!ok(right.value)) right.value = opts[0].value
  if (!ok(left.value)) left.value = 'original'
})

const vh = ref(window.innerHeight)
const onResize = () => { vh.value = window.innerHeight }
onMounted(() => window.addEventListener('resize', onResize))
onUnmounted(() => window.removeEventListener('resize', onResize))
// 右侧面板里：屏幕高度撑满窗口（减去顶栏、工具栏、选版本章节），「桌面」给固定宽度（面板宽度由内容决定）
const size = computed(() => {
  const [w, h, label] = DEVICES[device.value]
  if (!props.side) return [w, h, label]
  return [w || 720, Math.max(360, vh.value - 365), label]
})
const NOTE = '直接打开书里的章节文件渲染，和阅读器看到的一致。夜间、护眼模拟阅读器的强制改色；书里专为系统夜间模式写的样式以实机为准。暂为滚动阅读，不模拟翻页。'
</script>

<template>
  <div class="row controls">
    <div class="ctl"><span id="pv-device" class="muted small">屏宽</span>
      <div class="seg" role="group" aria-labelledby="pv-device"><button v-for="(d, k) in DEVICES" :key="k" :aria-pressed="device === k" @click="device = k">{{ d[2] }}</button></div></div>
    <div class="ctl"><span id="pv-theme" class="muted small">显示</span>
      <div class="seg" role="group" aria-labelledby="pv-theme">
        <button :aria-pressed="theme === 'day'" @click="theme = 'day'">日间</button>
        <button :aria-pressed="theme === 'night'" @click="theme = 'night'">夜间</button>
        <button :aria-pressed="theme === 'sepia'" @click="theme = 'sepia'">护眼</button>
      </div></div>
    <div class="ctl"><span id="pv-font" class="muted small">字号</span>
      <div class="seg" role="group" aria-labelledby="pv-font">
        <button aria-label="缩小字号" :disabled="fontScale <= 70" @click="fontScale = Math.max(70, fontScale - 10)">A−</button>
        <button class="num" :aria-label="`字号 ${fontScale}%，点按恢复 100%`" @click="fontScale = 100">{{ fontScale }}%</button>
        <button aria-label="放大字号" :disabled="fontScale >= 200" @click="fontScale = Math.min(200, fontScale + 10)">A+</button>
      </div></div>
    <label v-if="!rid" class="small check"><input v-model="compare" type="checkbox" /> 并排对比</label>
    <details v-if="side" class="help">
      <summary class="muted small" aria-label="预览说明">说明</summary>
      <p class="small muted">{{ NOTE }}</p>
    </details>
  </div>
  <p v-if="!side" class="muted small">{{ NOTE }}</p>
  <div v-if="rid" class="panes">
    <PreviewPane :rid="rid" :width="size[0]" :height="size[1]" :theme="theme" :font-scale="fontScale"
                 :start="startChapter" />
  </div>
  <div v-else class="panes" :class="{ two: compare }">
    <PreviewPane v-if="compare" v-model="left" :pid="pid" :options="options" :width="size[0]" :height="size[1]"
                 :theme="theme" :font-scale="fontScale" :start="startChapter" />
    <PreviewPane v-model="right" :pid="pid" :options="options" :width="size[0]" :height="size[1]"
                 :theme="theme" :font-scale="fontScale" :start="startChapter" />
  </div>
</template>

<style scoped>
.controls { gap: 8px 14px; flex-wrap: wrap; margin-bottom: 8px; }
.ctl { display: inline-flex; align-items: center; gap: 6px; }
.help { border: none; padding: 0; position: relative; }
.help summary { list-style: none; padding: 2px 6px; }
.help summary::-webkit-details-marker { display: none; }
.help[open] p { position: absolute; right: 0; top: 100%; z-index: 5; width: 280px; margin: 4px 0 0; padding: 10px 12px;
  background: var(--sheet); border: 1px solid var(--rule); border-radius: var(--r); box-shadow: 0 10px 30px rgb(19 25 37 / .2); }
.panes { display: flex; gap: 20px; overflow-x: auto; padding-bottom: 6px; }
.panes > * { flex: 0 1 auto; }
.panes:not(.two) > * { margin: 0 auto; }
</style>
