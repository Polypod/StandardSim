<template>
  <div class="meeting-view">
    <header class="app-header">
      <div class="brand" @click="router.push('/')">STANDARDSIM</div>
      <nav class="tabs">
        <button v-for="t in tabs" :key="t.id" :class="{ active: tab === t.id }" :disabled="!t.enabled" @click="tab = t.id">
          {{ t.label }}
        </button>
      </nav>
      <div class="head-right">
        <span class="mono">{{ simulationId }}</span>
        <span class="status" :class="st.status">{{ st.status || '…' }}</span>
      </div>
    </header>

    <main class="content">
      <p class="notice">Simulated output. Company names only identify the authors of the public Tdocs used as input;
        delegates, statements, scores and outcomes are model-generated, not statements, positions or views of any
        company or person, and not predictions of 3GPP decisions.
        <a href="https://github.com/Polypod/StandardSim/blob/main/DISCLAIMER.md" target="_blank" rel="noopener">Disclaimer</a></p>
      <div v-if="error" class="error box">{{ error }}</div>

      <!-- Setup: preparation, issue map and delegates per agenda item -->
      <section v-if="tab === 'setup'">
        <div class="box bar">
          <div>
            <strong>{{ st.meeting }}</strong> · agenda items {{ (st.items || []).join(', ') }} · {{ st.runs }} runs
            <div class="hint" v-if="progressText">{{ progressText }}</div>
            <div class="progress" v-if="progressPct !== null"><div :style="{ width: progressPct + '%' }"></div></div>
          </div>
          <div class="actions">
            <button v-if="['prepared', 'stopped'].includes(st.status) || (st.status === 'failed' && canResume)"
                    class="primary" @click="act(startMeeting)">{{ st.status === 'prepared' ? 'Start simulation' : 'Resume' }}</button>
            <button v-if="st.status === 'failed' && !canResume" @click="act(retryMeeting)">Retry</button>
            <button v-if="['preparing', 'running'].includes(st.status)" @click="act(stopMeeting)">Stop</button>
          </div>
        </div>
        <pre v-if="st.error" class="error box">{{ st.error }}</pre>
        <div v-for="it in setup" :key="it.agenda_item" class="box">
          <h3>{{ it.agenda_item }} <span class="hint" v-if="it.ready">{{ it.tdocs }} Tdocs · {{ it.issues.length }} issues ·
            {{ it.delegates.length }} delegates of {{ it.companies.length }} companies</span></h3>
          <p v-if="!it.ready" class="hint">Not prepared yet.</p>
          <template v-else>
            <div v-for="iss in it.issues" :key="iss.id" class="issue">
              <div class="issue-title"><span class="mono">{{ iss.id }}</span> {{ iss.title }}
                <span class="hint">{{ iss.exclusive ? 'one option at most' : 'options can coexist' }}</span></div>
              <div class="hint">{{ iss.question }}</div>
              <div v-for="o in iss.options" :key="o.id" class="opt">
                <span class="label">{{ o.label }}</span>
                <span class="sbar"><span :style="{ width: (o.support * 100) + '%' }"></span></span>
                <span class="mono small">{{ pct(o.support) }} support · likelihood score {{ score(o.likelihood) }}</span>
                <span class="hint small">{{ o.backers.join(', ') }}</span>
              </div>
            </div>
            <details>
              <summary>Companies and delegates</summary>
              <table>
                <tr><th>company</th><th>class</th><th>weight</th><th>Tdocs</th><th>delegates</th></tr>
                <tr v-for="c in it.companies" :key="c.name"><td>{{ c.name }}</td><td>{{ c.class }}</td>
                  <td>{{ c.weight }}</td><td>{{ c.tdocs }}</td><td>{{ c.delegates }}</td></tr>
              </table>
              <p v-for="a in it.audit" :key="a" class="hint">⚠ {{ a }}</p>
            </details>
          </template>
        </div>
      </section>

      <!-- Discussion: one run's threads, acts and the tally after each round -->
      <section v-if="tab === 'discussion'">
        <div class="box bar">
          <label>Agenda item <select v-model="ai"><option v-for="x in st.items" :key="x">{{ x }}</option></select></label>
          <label>Run <select v-model.number="run"><option v-for="r in st.runs" :key="r" :value="r - 1">{{ r }}</option></select></label>
          <span class="hint" v-if="st.status === 'running'">updates every 5 s</span>
        </div>
        <details v-for="t in threads" :key="t.issue" class="box thread" :open="t.acts.length > 0 && !t.outcome">
          <summary>
            <span class="mono">{{ t.issue }}</span> {{ t.title }}
            <span class="outcome">{{ outcomeText(t) }}</span>
          </summary>
          <div class="hint">{{ t.question }}</div>
          <table v-if="t.tallies.length" class="tally">
            <tr><th></th><th v-for="(lab, o) in t.options" :key="o">{{ lab }}</th></tr>
            <tr v-for="row in t.tallies" :key="row.after"><td class="hint">{{ row.after }}</td>
              <td v-for="(lab, o) in t.options" :key="o" class="mono">{{ pct(row.support[o]) }}</td></tr>
          </table>
          <div v-for="a in t.acts" :key="a.n" class="act">
            <span class="who">{{ a.speaker }}</span>
            <span class="chip" :class="a.act">{{ a.act }}{{ a.sustained ? ' (sustained)' : '' }}</span>
            <span class="hint small" v-if="a.option">{{ t.options[a.option] || a.option }}</span>
            <div class="said">{{ a.text }}</div>
          </div>
          <p v-for="c in t.compromises" :key="c.label" class="compromise">FL: {{ c.label }}<span v-if="c.ffs"> — FFS: {{ c.ffs }}</span></p>
        </details>
      </section>

      <!-- Result: per-proposal table first, then the report -->
      <section v-if="tab === 'result'">
        <div v-for="(ro, item) in readout" :key="item" class="box">
          <h3>{{ item }} · per proposal</h3>
          <table>
            <tr><th>rank</th><th>issue</th><th>option</th><th>likelihood score</th><th>simulated runs</th><th>backers</th></tr>
            <tr v-for="r in proposals(ro)" :key="r.o.id">
              <td class="mono">{{ r.o.rank }}</td><td>{{ r.iss.title }}</td><td>{{ r.o.label }}</td>
              <td class="mono">{{ score(r.o.likelihood) }}</td><td class="mono">{{ simText(r.o) }}</td>
              <td class="small">{{ r.o.backers.length }}</td>
            </tr>
          </table>
          <h4>Open for the next meeting</h4>
          <ul><li v-for="x in ro.open_agenda" :key="x.issue"><strong>{{ x.title }}</strong>: {{ x.why }} (leading: {{ x.leading }})</li></ul>
        </div>
        <article class="box report" v-html="reportHtml"></article>
      </section>

      <!-- Delegates: interviews grounded in the persona and its acts -->
      <section v-if="tab === 'delegates'" class="delegates">
        <div class="box list">
          <select v-model="ai"><option v-for="x in st.items" :key="x">{{ x }}</option></select>
          <div v-for="d in delegatesOf(ai)" :key="d.name" class="dl" :class="{ active: delegate === d.name }"
               @click="pick(d.name)">
            <div>{{ d.name }}</div><div class="hint small">{{ d.class }} · {{ d.seniority }} · {{ d.style }}</div>
          </div>
        </div>
        <div class="box chat">
          <p v-if="!delegate" class="hint">Pick a delegate. Answers come from its company's Tdoc positions and what it
            said in run 1; general knowledge is marked [background].</p>
          <div v-for="(m, k) in chat" :key="k" class="msg" :class="m.role"><span v-if="m.role === 'assistant'"
            class="hint small">Simulated answer, not a statement of {{ delegateCompany }}: </span>{{ m.content }}</div>
          <div v-if="asking" class="hint">…</div>
          <form v-if="delegate" @submit.prevent="ask"><input v-model="question" placeholder="Ask the delegate" />
            <button class="primary" :disabled="asking || !question.trim()">Ask</button></form>
        </div>
      </section>
    </main>
  </div>
</template>

<script setup>
import { ref, computed, watch, onMounted, onUnmounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { getMeeting, getMeetingSetup, startMeeting, stopMeeting, retryMeeting, getThreads, getReadout,
  getMeetingReport, interviewDelegate } from '../api/meeting'
import { renderMarkdown } from '../utils/markdown'

const props = defineProps({ simulationId: String })
const router = useRouter()
const st = ref({})
const setup = ref([])
const threads = ref([])
const readout = ref({})
const reportHtml = ref('')
const error = ref('')
const route = useRoute()
const tab = ref(route.query.tab || 'setup')   // ?tab= links straight to a tab
const ai = ref('')
const run = ref(0)
const delegate = ref('')
const chat = ref([])
const question = ref('')
const asking = ref(false)
let timer = null

const done = computed(() => st.value.status === 'completed')
const started = computed(() => ['running', 'stopped', 'failed', 'completed'].includes(st.value.status) && !!st.value.progress)
const canResume = computed(() => !!st.value.progress && st.value.progress.done < st.value.progress.total)
const tabs = computed(() => [
  { id: 'setup', label: 'Setup', enabled: true },
  { id: 'discussion', label: 'Discussion', enabled: started.value },
  { id: 'result', label: 'Result', enabled: done.value },
  { id: 'delegates', label: 'Delegates', enabled: done.value },
])
const progressText = computed(() => {
  const p = st.value.progress
  if (!p) return ''
  return st.value.status === 'preparing' ? `${p.step} ${p.message || ''}` : `${p.done} of ${p.total} threads finished`
})
const progressPct = computed(() => {
  const p = st.value.progress
  return p && p.total ? Math.round((100 * p.done) / p.total) : null
})

const score = (x) => (x === null || x === undefined ? '-' : x.toFixed(2))
const pct = (x) => (x === null || x === undefined ? '-' : `${Math.round(x * 100)}%`)
const simText = (o) => {
  const s = o.simulated
  if (!s.runs) return '-'
  const parts = [['agreed', 'agreed'], ['agreed_ffs', 'agreed, details FFS'], ['ffs', 'FFS']].filter(([k]) => s[k]).map(([k, n]) => `${s[k]}/${s.runs} ${n}`)
  return parts.join(', ') || `0/${s.runs} agreed`
}
const RESULT = { agreed: 'agreed', agreed_ffs: 'agreed, details FFS', ffs: 'FFS' }
const outcomeText = (t) => {
  if (!t.started) return 'not started'
  if (!t.outcome) return 'in discussion…'
  if (t.outcome.settled) return 'settled earlier'
  if (t.outcome.not_discussed) return 'not discussed'
  return t.outcome.decisions.map((d) => `${t.options[d.option] || d.option}: ${RESULT[d.result] || d.result}`).join('; ') || 'no decision'
}
const proposals = (ro) => ro.issues.flatMap((iss) => iss.options.map((o) => ({ iss, o }))).sort((a, b) => (a.o.rank || 1e9) - (b.o.rank || 1e9))
const delegatesOf = (item) => (setup.value.find((x) => x.agenda_item === item) || {}).delegates || []
const delegateCompany = computed(() => (delegatesOf(ai.value).find((d) => d.name === delegate.value) || {}).company || 'its company')
const pick = (name) => { delegate.value = name; chat.value = [] }

const act = async (fn) => {
  error.value = ''
  try { st.value = (await fn(props.simulationId)).data; await refresh() } catch (e) { error.value = e.message }
}

const loadThreads = async () => {
  if (!ai.value || !started.value) return
  threads.value = (await getThreads(props.simulationId, ai.value, run.value)).data.threads
}

const refresh = async () => {
  try {
    const prev = st.value.status
    st.value = (await getMeeting(props.simulationId)).data
    if (!ai.value && st.value.items) ai.value = st.value.items[0]
    if (prev !== st.value.status || !setup.value.length) setup.value = (await getMeetingSetup(props.simulationId)).data.items
    if (tab.value === 'discussion') await loadThreads()
    if (done.value && !reportHtml.value) {
      readout.value = (await getReadout(props.simulationId)).data
      reportHtml.value = renderMarkdown((await getMeetingReport(props.simulationId)).data.markdown)
    }
  } catch (e) {
    error.value = e.message
  }
}

const ask = async () => {
  const message = question.value.trim()
  asking.value = true
  error.value = ''
  try {
    const res = await interviewDelegate(props.simulationId, { ai: ai.value, delegate: delegate.value, message, history: chat.value })
    chat.value.push({ role: 'user', content: message }, { role: 'assistant', content: res.data.answer })
    question.value = ''
  } catch (e) {
    error.value = e.message
  } finally {
    asking.value = false
  }
}

watch([ai, run, tab], loadThreads)
onMounted(async () => {
  await refresh()
  if (done.value && !route.query.tab) tab.value = 'result'
  timer = setInterval(() => { if (['preparing', 'running'].includes(st.value.status)) refresh() }, 5000)
})
onUnmounted(() => clearInterval(timer))
</script>

<style scoped>
.meeting-view { height: 100vh; display: flex; flex-direction: column; background: #FAFAFA; font-family: 'Space Grotesk', 'Noto Sans SC', system-ui, sans-serif; color: #000; }
.app-header { display: flex; align-items: center; gap: 24px; padding: 0 20px; height: 56px; background: #FFF; border-bottom: 1px solid #EAEAEA; }
.brand { font-family: 'JetBrains Mono', monospace; font-weight: 800; cursor: pointer; }
.tabs { display: flex; gap: 4px; flex: 1; }
.tabs button { border: none; background: none; padding: 8px 14px; cursor: pointer; font-size: 14px; color: #666; }
.tabs button.active { color: #000; border-bottom: 2px solid #000; }
.tabs button:disabled { color: #CCC; cursor: default; }
.head-right { display: flex; gap: 12px; align-items: center; font-size: 13px; }
.content { flex: 1; overflow-y: auto; padding: 20px; display: flex; flex-direction: column; gap: 12px; }
.notice { margin: 0; font-size: 12px; color: #666; }
.box { background: #FFF; border: 1px solid #E5E5E5; padding: 14px 16px; }
.bar { display: flex; justify-content: space-between; align-items: center; gap: 16px; font-size: 13px; }
.actions { display: flex; gap: 8px; }
button { border: 1px solid #000; background: #FFF; padding: 6px 14px; cursor: pointer; font-size: 13px; }
button.primary { background: #000; color: #FFF; }
button:disabled { opacity: 0.4; cursor: default; }
h3 { margin: 0 0 10px; font-size: 15px; }
h4 { margin: 14px 0 6px; font-size: 13px; }
.hint { color: #777; font-size: 12px; }
.small { font-size: 12px; }
.mono { font-family: 'JetBrains Mono', monospace; }
.error { color: #C62828; font-size: 13px; white-space: pre-wrap; }
.status { font-family: 'JetBrains Mono', monospace; font-size: 12px; padding: 2px 8px; border: 1px solid #DDD; }
.status.completed { color: #2E7D32; } .status.failed { color: #C62828; } .status.running, .status.preparing { color: #FF5722; }
.progress { height: 4px; background: #EEE; margin-top: 6px; width: 320px; } .progress div { height: 100%; background: #000; }
.issue { padding: 8px 0; border-top: 1px solid #F2F2F2; }
.issue-title { font-size: 13px; font-weight: 600; }
.opt { display: grid; grid-template-columns: minmax(200px, 2fr) 120px 200px 2fr; gap: 10px; align-items: center; font-size: 13px; padding: 2px 0 2px 16px; }
.sbar { height: 6px; background: #EEE; } .sbar span { display: block; height: 100%; background: #000; }
table { border-collapse: collapse; width: 100%; font-size: 13px; margin-top: 6px; }
th, td { text-align: left; padding: 4px 8px; border-bottom: 1px solid #F0F0F0; vertical-align: top; }
th { color: #777; font-weight: 500; font-size: 12px; }
.thread summary { cursor: pointer; font-size: 14px; }
.outcome { display: block; font-size: 12px; color: #555; margin-left: 1.2em; }
.tally { width: auto; margin: 8px 0; }
.act { padding: 6px 0; border-top: 1px dashed #EEE; font-size: 13px; }
.who { font-weight: 600; margin-right: 8px; }
.chip { font-family: 'JetBrains Mono', monospace; font-size: 11px; padding: 1px 6px; border: 1px solid #CCC; margin-right: 6px; }
.chip.object { border-color: #C62828; color: #C62828; } .chip.support { border-color: #2E7D32; color: #2E7D32; }
.said { margin-top: 3px; color: #222; line-height: 1.5; }
.compromise { font-size: 13px; font-style: italic; }
.report :deep(table) { margin: 8px 0 14px; } .report :deep(h2) { font-size: 20px; } .report :deep(h3) { font-size: 17px; margin-top: 22px; }
.report :deep(h4) { font-size: 15px; } .report :deep(h5) { font-size: 14px; margin: 16px 0 4px; } .report :deep(p) { line-height: 1.6; font-size: 14px; }
.delegates { display: grid; grid-template-columns: 300px 1fr; gap: 12px; flex: 1; min-height: 0; }
.list { overflow-y: auto; } .list select { width: 100%; margin-bottom: 8px; }
.dl { padding: 6px; cursor: pointer; font-size: 13px; border-bottom: 1px solid #F2F2F2; } .dl.active { background: #F0F0F0; }
.chat { display: flex; flex-direction: column; gap: 8px; overflow-y: auto; }
.msg { padding: 8px 12px; font-size: 14px; line-height: 1.5; white-space: pre-wrap; max-width: 80%; }
.msg.user { align-self: flex-end; background: #000; color: #FFF; } .msg.assistant { align-self: flex-start; background: #F3F3F3; }
.chat form { display: flex; gap: 8px; margin-top: auto; } .chat input { flex: 1; padding: 6px 8px; border: 1px solid #CCC; }
</style>
