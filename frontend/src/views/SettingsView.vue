<script setup>
// 大模型设置（全局）：Claude 原生接口的地址、令牌、分任务模型。令牌只在保存时提交，页面上只显示末 4 位。
import { ref, computed, onMounted, onUnmounted } from 'vue'
import { api } from '../api.js'

const s = ref(null)
const form = ref({})
const error = ref('')
const notice = ref('')
const testing = ref(false)
const saving = ref(false)
const savedForm = ref('')
// 表单有没保存的改动：离开页面前提醒
const dirty = computed(() => !!s.value && JSON.stringify(form.value) !== savedForm.value)
const warnLeave = (e) => { if (dirty.value) { e.preventDefault(); e.returnValue = '' } }
onMounted(() => window.addEventListener('beforeunload', warnLeave))
onUnmounted(() => window.removeEventListener('beforeunload', warnLeave))

async function load() {
  try {
    s.value = await api.llmSettings()
    const { api_key, auth_token, effective_base_url, has_credentials, credential_source, ...rest } = s.value
    form.value = { ...rest, api_key: '', auth_token: '' }
    savedForm.value = JSON.stringify(form.value)
  } catch (e) { error.value = `读取设置失败：${e.message}` }
}

async function save() {
  error.value = notice.value = ''
  saving.value = true
  try {
    s.value = await api.saveLlmSettings(form.value)
    form.value.api_key = form.value.auth_token = ''
    savedForm.value = JSON.stringify(form.value)
    notice.value = '设置已保存'
  } catch (e) { error.value = `保存失败：${e.message}` } finally { saving.value = false }
}

async function clearToken(k) {
  if (!confirm(k === 'api_key' ? '清除已保存的 API key？' : '清除已保存的 Bearer 令牌？')) return
  error.value = notice.value = ''
  try {
    s.value = await api.saveLlmSettings({ [k]: null })
    notice.value = '已清除'
  } catch (e) { error.value = `清除失败：${e.message}` }
}

async function test() {
  testing.value = true
  error.value = notice.value = ''
  try {
    const r = await api.testLlm()
    notice.value = r.ok ? `连接正常：${r.model} @ ${r.base_url}，用时 ${r.seconds} 秒` : '连上了，但模型的回答不对：检查模型名是否正确'
  } catch (e) { error.value = `连接失败：${e.message}。检查接口地址和令牌，保存后再试。` } finally { testing.value = false }
}

onMounted(load)
</script>

<template>
  <div class="page-head">
    <h1>大模型设置</h1>
  </div>
  <p v-if="!s && error" class="notice error" role="alert">{{ error }}</p>
  <form v-if="s" class="card settings" @submit.prevent="save">
    <p class="muted small lead">用的是 Claude 原生接口（Anthropic 官方 SDK）。大模型只看书的片段、只给判断，结果在确认板上由你采纳后才生效。
      这里保存的设置存在服务器的 <code translate="no">data/settings.json</code>，优先于环境变量 <code translate="no">EPUBTS_LLM_*</code>（见仓库里的 <code translate="no">.env.example</code>）。</p>

    <fieldset class="group">
      <legend>连接</legend>
      <div class="grid">
        <span class="lbl">启用</span>
        <div><label class="check"><input id="llm-enabled" v-model="form.enabled" name="enabled" type="checkbox" /> 允许把书的片段发给大模型</label></div>

        <label class="lbl" for="llm-base">接口地址</label>
        <div><input id="llm-base" v-model="form.base_url" name="base_url" type="url" inputmode="url" autocomplete="off" spellcheck="false"
                    placeholder="留空 = 官方 https://api.anthropic.com…" aria-describedby="llm-base-help" />
          <div id="llm-base-help" class="muted small help">当前生效：<span class="mono" translate="no">{{ s.effective_base_url }}</span></div></div>

        <label class="lbl" for="llm-key">API key</label>
        <div><div class="inline"><input id="llm-key" v-model="form.api_key" name="api_key" type="password" autocomplete="off" spellcheck="false"
                    :placeholder="s.api_key ? `已保存（${s.api_key}），留空不改` : '官方密钥，走 x-api-key，如 sk-ant-…'" />
          <button v-if="s.api_key" type="button" class="sm danger" @click="clearToken('api_key')">清除</button></div></div>

        <label class="lbl" for="llm-token">Bearer 令牌</label>
        <div><div class="inline"><input id="llm-token" v-model="form.auth_token" name="auth_token" type="password" autocomplete="off" spellcheck="false"
                    :placeholder="s.auth_token ? `已保存（${s.auth_token}），留空不改` : '部分中转要求 Authorization: Bearer，填这里…'" aria-describedby="llm-token-help" />
          <button v-if="s.auth_token" type="button" class="sm danger" @click="clearToken('auth_token')">清除</button></div>
          <div id="llm-token-help" class="muted small help">令牌来源：{{ s.credential_source }}</div></div>
      </div>
    </fieldset>

    <fieldset class="group">
      <legend>模型</legend>
      <div class="grid">
        <label class="lbl" for="llm-light">轻量模型</label>
        <div><div class="inline"><input id="llm-light" v-model="form.model_light" name="model_light" autocomplete="off" spellcheck="false" translate="no" aria-describedby="llm-light-help" />
          <label class="small muted" for="llm-light-effort">努力程度</label>
          <select id="llm-light-effort" v-model="form.effort_light" name="effort_light"><option v-for="e in ['low', 'medium', 'high']" :key="e">{{ e }}</option></select></div>
          <div id="llm-light-help" class="muted small help">大批量的简单判断：段落样式、逐条核对结构、图片描述</div></div>

        <label class="lbl" for="llm-heavy">重型模型</label>
        <div><div class="inline"><input id="llm-heavy" v-model="form.model_heavy" name="model_heavy" autocomplete="off" spellcheck="false" translate="no" aria-describedby="llm-heavy-help" />
          <label class="small muted" for="llm-heavy-effort">努力程度</label>
          <select id="llm-heavy-effort" v-model="form.effort_heavy" name="effort_heavy"><option v-for="e in ['low', 'medium', 'high', 'xhigh']" :key="e">{{ e }}</option></select></div>
          <div id="llm-heavy-help" class="muted small help">需要通盘考虑的判断：标题层级、注释配对</div></div>

        <label class="lbl" for="llm-fallbacks">拒答兜底</label>
        <div><select id="llm-fallbacks" v-model="form.fallbacks" name="fallbacks" aria-describedby="llm-fallbacks-help">
            <option value="auto">自动（只在官方接口上开）</option><option value="on">开</option><option value="off">关</option>
          </select>
          <div id="llm-fallbacks-help" class="muted small help">模型因安全规则拒答时，由服务端改派其他模型接手（中转多半不支持）</div></div>

        <label class="lbl" for="llm-workers">并发数</label>
        <div><input id="llm-workers" v-model.number="form.max_workers" name="max_workers" type="number" inputmode="numeric" min="1" max="16" class="narrow" /></div>
      </div>
    </fieldset>

    <div aria-live="polite">
      <p v-if="error" class="notice error" role="alert">{{ error }}</p>
      <p v-if="notice" class="notice ok">{{ notice }}</p>
    </div>
    <div class="row foot">
      <button type="submit" class="primary" :disabled="saving">
        <span v-if="saving" class="spinner" aria-hidden="true"></span>{{ saving ? '保存中…' : '保存设置' }}</button>
      <button type="button" :disabled="testing" @click="test">
        <span v-if="testing" class="spinner" aria-hidden="true"></span>{{ testing ? '测试中…' : '测试连接' }}</button>
      <span class="muted small">测试会用轻量模型发一句很短的话<template v-if="dirty">；<span class="warn-text">有改动还没保存</span></template>。</span>
    </div>
  </form>
</template>

<style scoped>
.settings { max-width: 860px; }
.lead { margin-top: 0; }
.group { border-top: 1px solid var(--border); padding-top: 14px; margin-top: 18px; }
.group legend { font-family: var(--font-serif); font-weight: 700; font-size: 16px; padding: 0 8px 0 0; }
.grid { display: grid; grid-template-columns: 8em minmax(0, 1fr); gap: 14px 16px; align-items: start; margin-top: 6px; }
.lbl { padding-top: 7px; color: var(--muted); font-size: 14px; }
.grid > div > .check { padding-top: 7px; }
.inline { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.grid input:not([type=checkbox]):not(.narrow) { width: min(30em, 100%); }
.inline input:not(.narrow) { flex: 0 1 30em; min-width: 12em; }
.narrow { width: 6em; }
.help { margin-top: 4px; }
.foot { margin-top: 18px; }
@media (max-width: 640px) {
  .grid { grid-template-columns: 1fr; gap: 4px; }
  .lbl { padding-top: 10px; }
}
</style>
