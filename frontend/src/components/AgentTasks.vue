<script setup lang="ts">
import { onMounted, onUnmounted, ref, watch } from 'vue'

const props = defineProps<{ tripId: string }>()
interface Observation {
  id: string
  quote: string
  spoken_text: string
  trip_day: number
  state: string
  category: string
  commitment?: string
}
const observations = ref<Observation[]>([])
const reviewEdit = ref('')
const corrected = ref('')
const forget = ref('')
const categories: Record<string,string> = {
  nickname:'外号', experience:'经历', preference:'偏好', hypothesis:'待核实', wish:'愿望', promise:'约定',
  reminder:'提醒', unfinished:'未聊完', topic:'话题',
}
const reviewStates: Record<string,string> = {
  confirmed:'已确认', candidate:'待核实', muted:'已静音', observed:'来自对话', watching:'待跟进',
  deferred:'暂缓', completed:'已完成',
}
interface Plan {
  order: string[]
  names: string[]
  anchor: number
  conflicts: string[]
  legs: ({ minutes: number; meters: number; source: string; at: number } | null)[]
  days: { day: number; order: string[]; depart: number; drive: number; stop: number; reserve: number; finish: number }[]
}
interface Task {
  task_id: string
  revision: number
  status: string
  kind: string
  trip_id: string
  input: { goal: string; allow_cloud?: boolean; constraints?: { instruction?: string } }
  reason: string
  attempt: number
  source: string
  result_heard: boolean
  metrics: { slot?: string; model?: string; elapsed_ms?: number; tools?: number; tokens?: number }
  proposal_id?: string
  digest?: string
  expires_at?: number
  payload?: { summary: string; missing: string[]; notes?: string[]; plans?: Plan[];
              artifact?: { id: string; bytes: number; photos: number; digest: string };
              citations?: Record<string,{version:string; paragraph:number; text:string; name?:string}> }
  evidence_refs?: string[]
}
const names: Record<string,string> = {
  quick_lookup: '途中查询', route_plan: '行程规划', guide_analysis: '攻略分析', daily_review: '今日复盘',
  artifact_job: '制作报告', memory_review: '梳理记忆', topic_plan: '准备话题', commitment_review: '整理约定',
}
const statuses: Record<string,string> = {
  scheduled:'等待约定时间',
  queued:'已排队', running:'分析中', waiting_network:'等待连接', waiting_approval:'请核对方案',
  succeeded:'已完成', cancelled:'已取消', partial:'部分完成', failed:'未完成', paused:'已暂停',
  stale:'已失效', waiting_input:'需要补充资料', applying:'正在应用', reconciling:'核对中',
}
const tips: Record<string,string> = {
  NEED_LOCATION_OR_FILTER:'请补充可查询的地点、距离或城市名', TRIP_CHANGED:'切换旅程后已暂停查询',
  EVENING:'晚上七点后停车时整理', WORKER_ERROR:'后台进程意外退出，请重试', REJECTED:'已保留原行程',
  WORKSPACE_FULL:'工作区已满，请清理不再需要的委托', EXPIRED:'本次分析或确认已过期',
  PREEMPTED:'正在优先响应前台，稍后继续', SHUTDOWN:'上次停机时已保存进度',
  ValidationError:'模型结果格式不完整，已保留可用资料', INVALID_DRAFT:'引用校验未通过',
  LEASE_LOST:'本次分析已由新任务接管', RateLimitError:'模型繁忙，稍后重试',
  APITimeoutError:'模型请求超时',
  MODEL_BUDGET:'本次模型调用额度已用完', TOOL_BUDGET:'本次工具额度已用完', budget:'已达到本次分析的用量上限',
  WORKER_MISSING:'主机尚未安装慢脑运行环境', GUIDE_REQUIRED:'请先在旅程中导入攻略',
  PRIVATE_DATA:'资料可能含敏感信息，已暂停外发', NO_ENDPOINT:'本地模型不可用',
  APIConnectionError:'模型暂时无法连接', TIMEOUT:'本次分析超时', INPUT_CHANGED:'行程有变化，请重新分析',
}
const evidenceName = (name:string) => ({local:'本地旅程记录',itinerary:'当前行程',confirmed_wishes:'已确认心愿'} as Record<string,string>)[name] || name
const tasks = ref<Task[]>([])
const sourceFilter = ref('user')
const rowLimit = ref(15)
const hasMore = ref(false)
async function showTasks(reset=false) {
  if (reset) rowLimit.value=15
  else rowLimit.value+=15
  await refresh()
}
const config = ref<{ mode: string; shadow_result?:string; cloud: boolean; kinds: string[]; worker_installed: boolean; running:boolean;
  sandbox_enabled:boolean; workspace_bytes:number; last_error:string; counts:Record<string,number>;
  review_enabled:boolean; epoch:number; consent_revision:number; retention_days:number }>()
const privacyConfirm = ref('')
const kind = ref('route_plan')
const cloud = ref(false)
const maps = ref(false)
const photos = ref(false)
const conversation = ref(false)
const enrich = ref(false)
const days = ref(1)
const latest = ref('')
const depart = ref('08:00')
const reserve = ref(30)
const maxDrive = ref<number>()
const confirmedDays = ref<{day:number;depart:number;finish:number;drive:number;stop:number;reserve:number;names:string[];visited:number;priced_at:number}[]>([])
const route = ref<{ version:string; day:number; stops:{id:string; name:string}[] }>()
const required = ref<string[]>([])
const stays = ref<string[]>([])
const duration = ref<Record<string,number>>({})
async function readRoute() {
  try {
    const next = await api('itinerary')
    if (next.version !== route.value?.version) {
      if (route.value) note.value = '行程有变化，请重新选择住宿和停留点'
      stays.value = []
      required.value = []
      duration.value = {}
    }
    route.value = next
  } catch { note.value = '暂时无法读取路线，请收起再展开重试' }
}
const approval = ref<{ id: string; nonce: string; expires_at: number; request_id: string }>()
const goal = ref('')
const files = ref<File[]>([])
const picker = ref<HTMLInputElement>()
function selectFiles(event: Event) {
  const input = event.target as HTMLInputElement
  const chosen = Array.from(input.files || [])
  if (chosen.length > 4 || chosen.some(file => file.size > 240000 || !/\.(md|txt)$/i.test(file.name))) {
    note.value = '每次最多选择四份 Markdown 或 TXT 攻略，每份不超过 240 KB'
    input.value = ''
    files.value = []
    return
  }
  note.value = ''
  files.value = chosen
}
const note = ref('')
const pending = ref(false)
const confirmId = ref('')
const editId = ref('')
const retainCloud = ref(false)
const change = ref('')
let timer = 0, request = 0, seq = 0
let previous = '', key = ''
const nonce = () => Array.from(crypto.getRandomValues(new Uint32Array(4))).join('-')
const client = nonce()
const timeLabel = (min: number) => String(Math.floor(min / 60)).padStart(2,'0') + ':' + String(min % 60).padStart(2,'0')
const localTime = (ms: number) => new Date(ms).toLocaleTimeString('zh-CN', {hour:'2-digit',minute:'2-digit'})

async function api(path: string, body?: object) {
  const headers: Record<string,string> = { 'X-Trip-Id': encodeURIComponent(props.tripId), 'X-Agent-Client': client }
  if (body) {
    headers['Content-Type'] = 'application/json'
    const signature = path + JSON.stringify(body)
    if (signature !== previous) {
      previous = signature
      key = nonce()
    }
    headers['Idempotency-Key'] = key
  }
  const response = await fetch('/api/agent/' + path, {
    headers, method: body ? 'POST' : 'GET', body: body ? JSON.stringify(body) : undefined,
    signal: AbortSignal.timeout(5000), cache: 'no-store',
  })
  if (response.status === 403) throw new Error('403')
  if (!response.ok) throw new Error(String(response.status))
  return response.json()
}
async function refresh() {
  const turn = ++request
  try {
    const [settings, snapshot, items, itinerary] = await Promise.all([api('diagnostics'), api('tasks?source='+sourceFilter.value+'&limit='+Math.min(100,rowLimit.value)), api('observations'), api('itinerary').catch(()=>undefined)])
    if (turn !== request) return
    config.value = settings
    confirmedDays.value=itinerary?.confirmed_days || []
    observations.value = items
    if (!settings.kinds.includes(kind.value)) kind.value = settings.kinds[0]
    tasks.value = snapshot.tasks.filter((t: Task) => t.trip_id === props.tripId)
    hasMore.value = !!snapshot.next_cursor
    seq = snapshot.seq
    if (note.value === '连接暂时中断') note.value = ''
  } catch {
    if (turn === request) note.value = '连接暂时中断'
  }
}
async function review(id: string, action: string) {
  if (pending.value) return
  if (action === 'forget' && forget.value !== id) {
    forget.value = id
    return
  }
  pending.value = true
  try {
    await api('observations/' + id, { action, correction: action === 'correct' ? corrected.value : '' })
    forget.value = reviewEdit.value = corrected.value = ''
    note.value = '旅伴记录已更新'
  } catch {
    note.value = '未能确认变更，请重新核对'
  } finally {
    await refresh()
    pending.value = false
  }
}
async function privacy(action:string) {
  if (pending.value || !config.value) return
  const {epoch, consent_revision} = config.value
  const signature = [epoch, consent_revision, action].join('-')
  if (privacyConfirm.value !== signature) {
    privacyConfirm.value = signature
    return
  }
  pending.value = true
  try {
    await api('privacy', { action, epoch, consent_revision })
    note.value = action === 'clear' ? '已清除本旅程的委托与提炼记录' : '隐私设置已更新'
    tasks.value = []
    observations.value = []
    approval.value = undefined
  } catch {
    note.value = '状态已变化，操作未确认，请重新核对'
  } finally {
    privacyConfirm.value = ''
    await refresh()
    pending.value = false
  }
}
async function submit(task?: Task, action = '') {
  if (pending.value) return
  if (action === 'cancel' && confirmId.value !== task?.task_id) {
    confirmId.value = task!.task_id
    return
  }
  pending.value = true
  note.value = ''
  try {
    if (task) {
      await api('tasks/' + task.task_id + '/actions', {
        action, expected_revision: task.revision, request_id: nonce(),
        retain_cloud: action === 'amend' && !!config.value?.cloud && retainCloud.value,
        constraints: action === 'amend' ? { instruction: change.value.trim() } : undefined,
      })
    } else {
      const [hour,minute] = latest.value.split(':').map(Number)
      const [startHour,startMinute] = depart.value.split(':').map(Number)
      const report = ['artifact_job','daily_review'].includes(kind.value)
      const source_refs = report ? [photos.value ? 'photos' : '',conversation.value ? 'conversation' : ''].filter(Boolean) : []
      const constraints = kind.value === 'route_plan'
        ? { days: days.value, depart_min:startHour*60+startMinute, reserve_min:reserve.value,
            max_drive_min:maxDrive.value || undefined, required_nodes:required.value,
            fixed_stays:stays.value.slice(0,days.value-1), itinerary_version:route.value?.version,
            stop_minutes:Object.fromEntries(Object.entries(duration.value).filter(([,v])=>v>0)),
            latest_min: latest.value ? hour * 60 + minute : undefined } : report ? { enrich: enrich.value } : {}
      const guides = kind.value === 'guide_analysis' ? await Promise.all(files.value.map(async file =>
        ({name:file.name, text:new TextDecoder('utf-8',{fatal:true}).decode(await file.arrayBuffer())}))) : []
      await api('tasks', { goal: goal.value.trim(), kind: kind.value, constraints,source_refs,guides,
        allow_maps: ['quick_lookup','route_plan'].includes(kind.value) && maps.value, allow_cloud: kind.value !== 'quick_lookup' && !!config.value?.cloud && cloud.value })
      route.value = undefined
      required.value = stays.value = []
      duration.value = {}
      sourceFilter.value = 'user'
      goal.value = ''
      files.value = []
      if (picker.value) picker.value.value = ''
      maps.value = cloud.value = false
      photos.value = conversation.value = enrich.value = false
    }
    previous = confirmId.value = editId.value = change.value = ''
  } catch (e) {
    note.value = String(e).includes('429') ? '委托已排满，请稍后提交或取消不需要的任务' : String(e).includes('403') ? '请在主机操作，或设置访问密码后登录平板' : String(e).includes('409') ? '任务或旅程已变更，请核对最新状态' : '操作结果待核对，请查看任务列表'
  } finally {
    await refresh()
    pending.value = false
  }
}
async function decide(task: Task, reject = false) {
  if (pending.value || !task.proposal_id) return
  pending.value = true
  note.value = ''
  const base = 'proposals/' + task.proposal_id
  const lock = { revision: task.revision, digest: task.digest }
  const current = approval.value
  try {
    if (!reject && (!current || current.id !== task.proposal_id || current.expires_at <= Date.now())) {
      const result = await api(base + '/prepare', lock)
      approval.value = { id: task.proposal_id, nonce: result.nonce, request_id: nonce(), expires_at: result.expires_at }
    } else {
      const receipt = await api(base + '/decision', { ...lock, decision: reject ? 'reject' : 'approve',
        nonce: reject ? undefined : current?.nonce, request_id: reject ? nonce() : current?.request_id })
      note.value = reject ? '已保留原行程' : '路线已更新至第 ' + receipt.route_revision + ' 版，详细路径待刷新'
      approval.value = undefined
    }
  } catch (e) {
    if (String(e).includes('403')) note.value = '请在主机操作，或设置访问密码后登录平板'
    else if (String(e).includes('409')) {
      approval.value = undefined
      note.value = '确认已过期或行程有变化，请重新核对'
    } else note.value = '连接中断，请核对当前行程和委托状态'
  } finally {
    await refresh()
    pending.value = false
  }
}
function changed(e: Event) {
  const data = (e as CustomEvent).detail
  if (data.trip_id === props.tripId && data.event_seq > seq) void refresh()
}
watch(kind, () => { maps.value = cloud.value = false })
onMounted(() => {
  void refresh()
  window.addEventListener('trailmate-agent', changed)
  timer = window.setInterval(() => { if (!document.hidden) void refresh() }, 10000)
})
onUnmounted(() => {
  window.removeEventListener('trailmate-agent', changed)
  window.clearInterval(timer)
})
</script>

<template>
  <section class="delegates">
    <p v-if="!config">正在读取本次旅程的委托…</p>
    <p v-else-if="config.mode === 'shadow'">隔离自检 · {{ config.shadow_result === 'passed' ? '通过' : config.shadow_result === 'failed' ? '未通过，请检查运行环境' : '运行中' }}</p>
    <p v-else-if="config.mode !== 'active'">主机未开启后台委托。仍可查看已有结果。</p>
    <form v-else @submit.prevent="submit()">
      <p v-if="!config.worker_installed">模型环境尚未安装，当前仅能整理本地资料和生成基础报告。</p>
      <select v-model="kind" aria-label="委托类型">
        <option v-for="k in config.kinds" :key="k" :value="k">{{ names[k] }}</option>
      </select>
      <textarea v-model="goal" maxlength="2000" rows="3" aria-label="委托内容"
        :placeholder="kind === 'quick_lookup' ? '附近有加油站吗' : kind === 'guide_analysis' ? '找出已导入攻略中有冲突的安排' : '帮我检查当前行程，列出需要提前确认的事项'" />
      <template v-if="kind === 'guide_analysis'">
        <label>临时对比攻略 <input type="file" accept=".txt,.md" multiple ref="picker" @change="selectFiles" /></label>
        <small>可选最多四份 UTF-8 文本，每份最多 240 KB。未选择文件时使用本旅程已导入的攻略。长文按关键词抽取相关段落。</small>
      </template>
      <template v-if="kind === 'route_plan'">
        <footer>
          <label>天数 <input v-model.number="days" type="number" min="1" max="30" required /></label>
          <label>每天出发 <input v-model="depart" type="time" required /></label>
          <label>最晚抵达 <input v-model="latest" type="time" /></label>
        </footer>
        <details @toggle="($event.target as HTMLDetailsElement).open && readRoute()">
          <summary>固定住宿、必去点与行车限制</summary>
          <footer>
            <label>每天预留（分钟）<input v-model.number="reserve" type="number" min="0" max="1439" required /></label>
            <label>每天最多驾驶（分钟）<input v-model.number="maxDrive" type="number" min="1" max="1439" placeholder="不限" /></label>
          </footer>
          <template v-if="route?.stops.length">
            <footer v-for="(stop,i) in route.stops" :key="stop.id">
              <label><input type="checkbox" v-model="required" :value="stop.id" /> 必去 · {{ i+1 }} {{ stop.name }}</label>
              <label>停留（分钟）<input type="number" v-model.number="duration[stop.id]" min="0" max="1439" /></label>
            </footer>
            <footer v-for="i in Math.min(Math.max(0,Math.floor(Number(days)||1)-1),29)" :key="i">
              <label>第 {{ route.day+i-1 }} 天住宿
                <select :value="stays[i-1] || ''" :disabled="i>stays.length+1"
                  @change="e => { const id=(e.target as HTMLSelectElement).value; stays.splice(i-1,stays.length,...(id?[id]:[])) }">
                  <option value="">由旅伴安排</option>
                  <option v-for="(stop,j) in route.stops" :key="stop.id" :value="stop.id"
                    :disabled="stays.slice(0,i-1).includes(stop.id)">{{ j+1 }} {{ stop.name }}</option>
                </select>
              </label>
            </footer>
            <small>固定住宿从第一晚连续指定。修改某一晚后请重新核对后续住宿。</small>
          </template>
          <small v-else-if="route">本次旅程暂无可安排的后续节点。</small>
        </details>
        <label><input v-model="maps" type="checkbox" /> 允许向高德发送路线节点以核对分段车程</label>
        <small>如需天黑前到达，请明确填写最晚抵达时间。缺少道路耗时只生成草稿。</small>
      </template>
      <template v-if="['artifact_job','daily_review'].includes(kind)">
        <small>本地报告包含时间轴、里程、爬升、手账和未完成事项。每日复盘只整理当天。</small>
        <label><input v-model="photos" type="checkbox" /> 包含每日最多三张去重照片副本</label>
        <label><input v-model="conversation" type="checkbox" /> 本地附件包含近期已记录的对话</label>
        <label><input v-model="enrich" type="checkbox" /> 使用模型补充建议</label>
      </template>
      <template v-if="kind === 'quick_lookup'">
        <small>可输入“前方30公里内有充电站吗”或“成都天气怎么样”。地点距离按直线估算，默认查本地路书和天气缓存。</small>
        <label><input v-model="maps" type="checkbox" /> 允许本次向地图或天气服务发送位置或城市名</label>
      </template>
      <label v-else-if="config.cloud"><input v-model="cloud" type="checkbox" /> 本次允许云端分析委托、路线名称及{{ ['artifact_job','daily_review'].includes(kind) ? '分日轨迹统计' : '所选攻略' }}</label>
      <button class="send" :disabled="pending || !goal.trim() || !kind">交给旅伴</button>
    </form>
    <p role="status" v-if="note">{{ note }}</p>
    <details v-if="confirmedDays.length">
      <summary>已确认的分日安排 · {{ confirmedDays.length }} 天</summary>
      <small>以下时间为确认时的估算，出发前请核对实时路况。</small>
      <article v-for="day in confirmedDays" :key="day.day">
        <strong>第 {{ day.day }} 天 · {{ timeLabel(day.depart) }} – {{ timeLabel(day.finish) }}</strong>
        <p>{{ day.names.join(' → ') }}</p>
        <small>驾驶 {{ day.drive }} 分钟 · 停留 {{ day.stop }} 分钟 · 预留 {{ day.reserve }} 分钟</small>
        <span>已打卡 {{ day.visited }}/{{ day.names.length - 1 }} 个到达点</span>
      </article>
    </details>
    <details v-if="config">
      <summary>运行状态 · {{ config.running ? '已启动' : '未启动' }} · {{ config.counts.queued || 0 }} 项排队</summary>
      <small>
        工作区 {{ (config.workspace_bytes / 1048576).toFixed(1) }} MB ·
        {{ config.sandbox_enabled ? '已允许隔离复核' : '命令执行已关闭' }}
        <span v-if="config.last_error"> · {{ tips[config.last_error] || config.last_error }}</span>
      </small>
    </details>
    <details v-if="config?.mode === 'active'">
      <summary>本次旅程的隐私与清理</summary>
      <p>委托中的自动整理仅使用本机对话，开关只影响本旅程新增的委托记忆。完成的委托与报告默认保留 {{ config.retention_days }} 天。清理会删除委托、报告和提炼记录，保留原对话、手账、照片与已生效的路线。</p>
      <p v-if="privacyConfirm">更改设置会让当前待处理的委托与旧确认失效。请再次点击确认。</p>
      <footer>
        <button v-if="config.review_enabled" @click="privacy('disable')">{{ privacyConfirm.endsWith('-disable') ? '确认关闭' : '关闭自动整理' }}</button>
        <button v-else @click="privacy('enable')">{{ privacyConfirm.endsWith('-enable') ? '确认开启' : '从现在开始整理' }}</button>
        <button @click="privacy('clear')">{{ privacyConfirm.endsWith('-clear') ? '确认清理' : '清理本旅程委托' }}</button>
        <button v-if="privacyConfirm" @click="privacyConfirm = ''">返回</button>
      </footer>
    </details>
    <details v-if="observations.length">
      <summary>旅伴记忆与约定（{{ observations.length }}）</summary>
      <article v-for="item in observations" :key="item.id">
        <header>第 {{ item.trip_day }} 天 · {{ categories[item.category] }}
          <strong>{{ reviewStates[item.commitment || item.state] }}</strong>
        </header>
        <h4>{{ item.quote }}</h4>
        <details><summary>查看原话</summary>{{ item.spoken_text }}</details>
        <footer>
          <button v-if="item.state === 'candidate' || (item.category === 'wish' && item.commitment === 'watching')" @click="review(item.id,'confirm')">属实</button>
          <button v-if="item.commitment && item.commitment !== 'completed'" @click="review(item.id,'complete')">标为完成</button>
          <button v-if="['watching','confirmed'].includes(item.commitment || '')" @click="review(item.id,'defer')">稍后再说</button>
          <button v-if="item.commitment === 'deferred' || item.state === 'muted'" @click="review(item.id,'confirm')">恢复跟进</button>
          <button @click="reviewEdit = item.id; corrected = item.quote">纠正</button>
          <button v-if="item.state !== 'muted'" @click="review(item.id,'mute')">静音</button>
          <button @click="review(item.id,'forget')">{{ forget === item.id ? '确认清除此轮提炼记录' : '忘记此轮' }}</button>
        </footer>
        <form v-if="reviewEdit === item.id" @submit.prevent="review(item.id,'correct')">
          <textarea v-model="corrected" maxlength="140" />
          <button :disabled="!corrected.trim() || pending">保存纠正</button>
        </form>
      </article>
    </details>
    <footer>
      <select aria-label="委托来源" v-model="sourceFilter" @change="showTasks(true)">
        <option value="user">我的委托</option>
        <option value="reassessment">行程变化复核</option>
        <option value="review">自动整理记录</option>
      </select>
    </footer>
    <p v-if="config && !tasks.length">本次旅程还没有这类记录</p>
    <article v-for="t in tasks" :key="t.task_id">
      <header>{{ names[t.kind] }} · 第 {{ t.revision }} 版 <strong>{{ statuses[t.status] }}</strong></header>
      <h4>{{ t.input.goal }}</h4>
      <p v-if="t.input.constraints?.instruction" style="white-space:pre-line">补充要求 · {{ t.input.constraints.instruction }}</p>
      <small v-if="t.source === 'user' && ['waiting_approval','partial','succeeded'].includes(t.status)">
        {{ t.result_heard ? '已播报结果提示' : '暂无结果提示播放回执' }}
      </small>
      <p v-if="t.reason">{{ tips[t.reason] || t.reason }}</p>
      <details v-if="t.metrics?.slot">
        <summary>执行情况 · {{ t.metrics.model || '本地统计' }}</summary>
        <small>{{ t.metrics.slot }} · 尝试 {{ t.attempt }} 次 · {{ t.metrics.elapsed_ms ?? '未知' }} 毫秒 ·
          {{ t.metrics.tools ?? '未知' }} 次工具 · {{ t.metrics.tokens ?? '未知' }} Token</small>
      </details>
      <div v-if="t.payload" class="report">{{ t.payload.summary }}</div>
      <a v-if="t.payload?.artifact" :href="'/api/agent/artifacts/' + t.payload.artifact.id" download>
        下载旅行报告 · {{ Math.ceil(t.payload.artifact.bytes / 1024) }} KB · {{ t.payload.artifact.photos }} 张照片
      </a>
      <section v-for="(plan,idx) in t.payload?.plans" :key="idx" class="plan">
        <strong>{{ idx ? '建议顺序' : '分析时的路线' }}</strong>
        <div>{{ plan.names.slice(plan.anchor).join(' → ') }}</div>
        <div v-for="day in plan.days" :key="day.day">
          第 {{ day.day }} 天 · {{ timeLabel(day.depart) }} – {{ timeLabel(day.finish) }}
          <p>{{ day.order.map(k => plan.names[plan.order.indexOf(k)]).join(' → ') }}</p>
          <small>驾驶 {{ day.drive }} 分钟 · 停留 {{ day.stop }} 分钟 · 预留 {{ day.reserve }} 分钟</small>
        </div>
        <p v-for="reason in plan.conflicts" :key="reason">{{ reason }}</p>
        <details>
          <summary>查看分段依据</summary>
          <div v-for="(leg,i) in plan.legs" :key="i">
            {{ plan.names[plan.anchor+i] }} → {{ plan.names[plan.anchor+i+1] }}
            <small v-if="leg">{{ (leg.meters / 1000).toFixed(1) }} 公里 · {{ leg.minutes }} 分钟 · {{ leg.source }} {{ localTime(leg.at) }}</small>
            <small v-else>暂无道路数据</small>
          </div>
        </details>
      </section>
      <template v-if="t.status === 'waiting_approval' && t.proposal_id">
        <p v-if="approval?.id === t.proposal_id">再次点击将替换后续路线，确认有效至 {{ localTime(approval.expires_at) }}</p>
        <footer>
          <button class="send" :disabled="pending" @click="decide(t)">{{ approval?.id === t.proposal_id ? '确认应用新路线' : '核对改道方案' }}</button>
          <button :disabled="pending" @click="decide(t,true)">保留原行程</button>
        </footer>
      </template>
      <p v-if="t.payload?.missing.length">待核实 · {{ t.payload.missing.join('、') }}</p>
      <p v-if="t.payload?.notes?.length">说明 · {{ t.payload.notes.join('、') }}</p>
      <small v-if="t.evidence_refs?.length">依据 · {{ t.evidence_refs.map(evidenceName).join('、') }}</small>
      <details v-for="(source,refId) in t.payload?.citations" :key="refId">
        <summary>{{ refId }} · {{ source.name || '原攻略' }}第 {{ source.paragraph }} 段 · {{ source.version.slice(0,8) }}</summary>
        <div class="report">{{ source.text }}</div>
      </details>
      <footer>
        <button v-if="['queued','running','waiting_network'].includes(t.status)" @click="submit(t,'pause')">暂停</button>
        <button v-if="['paused','waiting_network'].includes(t.status)" @click="submit(t,'resume')">{{ t.reason === 'PRIVATE_DATA' ? '关闭外发并在本机继续' : '继续' }}</button>
        <button v-if="['cancelled','failed','partial','stale','waiting_input'].includes(t.status)" @click="submit(t,'retry')">重新分析</button>
        <button v-if="!['applying','reconciling','cancelled'].includes(t.status)"
          @click="editId = editId === t.task_id ? '' : t.task_id; change = ''; retainCloud = false">补充要求</button>
        <button v-if="['scheduled','queued','running','waiting_network','waiting_input','paused','waiting_approval'].includes(t.status)"
          @click="submit(t,'cancel')">{{ confirmId === t.task_id ? '确认取消' : '取消委托' }}</button>
      </footer>
      <form v-if="editId === t.task_id" @submit.prevent="submit(t,'amend')">
        <textarea v-model="change" maxlength="1000" placeholder="追加要求，保留已有约束" />
        <label v-if="config?.cloud && t.input.allow_cloud">
          <input type="checkbox" v-model="retainCloud" /> 允许把补充要求和原授权资料发给云端模型
        </label>
        <button :disabled="pending || !change.trim()">按新要求分析</button>
      </form>
    </article>
    <button v-if="hasMore && rowLimit < 100" @click="showTasks()">查看更早的记录</button>
  </section>
</template>

<style scoped>
.delegates { color:#dfe9f2; width:100%; overflow-wrap:anywhere; font-size:16px; line-height:1.6 }
form,article { display:grid; gap:12px; background:#10151d; border:1px solid #263444; padding:16px; border-radius:16px; margin-bottom:14px }
select,textarea,button { background:#090a0f; color:inherit; border:1px solid #354454; border-radius:12px; padding:10px 14px; font:inherit; min-width:0 }
textarea { resize:vertical; box-sizing:border-box; width:100% }
input:not([type=checkbox]) { color-scheme:dark; color:inherit; background:#090a0f; padding:8px; font:inherit; border:1px solid #354454; border-radius:8px }
.plan { border-left:2px solid #428675; padding-left:12px; display:grid; gap:8px }
details footer { margin-top:10px; align-items:center }
input[type=number] { width:6em }
select { max-width:100% }
summary { cursor:pointer; color:#9bdcca }
a { color:#88e7ce; padding:12px 0 }
button { cursor:pointer; min-height:44px }
button:disabled { opacity:.45 }
.send { background:#88e7ce; color:#09211c; font-weight:700 }
p,small,label { color:#afbecf }
h4,p { margin:0 }
header,footer { display:flex; flex-wrap:wrap; gap:8px }
header { justify-content:space-between; color:#afbecf }
strong { color:#88e7ce }
.report { white-space:pre-wrap }
</style>
