<template>
  <div class="meeting-setup">
    <section class="card">
      <h3>Agenda items</h3>
      <p class="hint">From the Tdocs' front matter. Each chosen item is simulated on its own: issues and options from
        the contributions, one company per contributor, the meeting's discussion and chair rule.</p>
      <div v-if="loading" class="hint">Loading…</div>
      <div v-else-if="error" class="error">{{ error }}</div>
      <template v-else>
        <label v-for="(it, ai) in items" :key="ai" class="item" :class="{ disabled: !it.meeting }">
          <input type="checkbox" :value="ai" v-model="chosen" :disabled="!it.meeting" />
          <span class="ai">{{ ai }}</span>
          <span class="title">{{ it.title }}</span>
          <span class="meta">{{ it.tdocs }} Tdocs · {{ it.meeting || 'several meetings: ' + it.meetings.join(', ') }}</span>
        </label>
        <p v-if="!Object.keys(items).length" class="error">No Tdoc with front matter (meeting, agenda item) in this
          project: upload Tdocs converted by the 3GPP ingest.</p>
        <p v-if="refused.length" class="hint">Not used ({{ refused.length }} files without front matter):
          {{ refused.slice(0, 8).join(', ') }}{{ refused.length > 8 ? ' …' : '' }}</p>
        <div class="row">
          <label>Runs per item <input type="number" min="1" max="10" v-model.number="runs" /></label>
          <button class="primary" :disabled="!chosen.length || creating" @click="create">
            {{ creating ? 'Starting…' : 'Prepare simulation' }}
          </button>
        </div>
        <p class="hint">Preparing reads every Tdoc of the chosen items with the local model (issue map, positions,
          delegates): a few minutes per item. Nothing runs until you start it.</p>
      </template>
    </section>

    <section v-if="existing.length" class="card">
      <h3>Simulations of this project</h3>
      <div v-for="s in existing" :key="s.simulation_id" class="sim" @click="open(s.simulation_id)">
        <span class="mono">{{ s.simulation_id }}</span>
        <span>{{ s.items.join(', ') }}</span>
        <span class="status" :class="s.status">{{ s.status }}</span>
        <span class="meta">{{ new Date(s.created_at).toLocaleString() }}</span>
      </div>
    </section>

    <div class="row">
      <button @click="$emit('go-back')">← Graph</button>
    </div>
  </div>
</template>

<script setup>
import { ref, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { getAgendaItems, createMeeting, listMeetings } from '../api/meeting'

const props = defineProps({ projectData: Object })
defineEmits(['go-back'])
const router = useRouter()

const items = ref({})
const refused = ref([])
const chosen = ref([])
const runs = ref(5)
const loading = ref(true)
const creating = ref(false)
const error = ref('')
const existing = ref([])

const open = (id) => router.push({ name: 'Meeting', params: { simulationId: id } })

const create = async () => {
  creating.value = true
  error.value = ''
  try {
    const res = await createMeeting({ project_id: props.projectData.project_id, items: chosen.value, runs: runs.value })
    open(res.data.simulation_id)
  } catch (e) {
    error.value = e.message
  } finally {
    creating.value = false
  }
}

onMounted(async () => {
  try {
    const [it, ls] = await Promise.all([getAgendaItems(props.projectData.project_id),
      listMeetings(props.projectData.project_id)])
    items.value = it.data.items
    refused.value = it.data.refused
    chosen.value = Object.keys(it.data.items).filter((ai) => it.data.items[ai].default)
    existing.value = ls.data
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
})
</script>

<style scoped>
.meeting-setup { padding: 20px; display: flex; flex-direction: column; gap: 16px; overflow-y: auto; height: 100%; box-sizing: border-box; }
.card { border: 1px solid #E5E5E5; padding: 16px; background: #FFF; }
h3 { margin: 0 0 8px; font-size: 15px; }
.hint { color: #666; font-size: 12px; line-height: 1.5; }
.error { color: #C62828; font-size: 13px; }
.item { display: grid; grid-template-columns: 20px 80px 1fr auto; gap: 8px; align-items: center; padding: 6px 0; border-bottom: 1px solid #F2F2F2; font-size: 13px; cursor: pointer; }
.item.disabled { color: #AAA; cursor: default; }
.ai, .mono { font-family: 'JetBrains Mono', monospace; }
.meta { color: #888; font-size: 12px; }
.row { display: flex; gap: 12px; align-items: center; margin-top: 12px; font-size: 13px; }
.row input { width: 56px; margin-left: 6px; }
button { border: 1px solid #000; background: #FFF; padding: 6px 14px; cursor: pointer; font-size: 13px; }
button.primary { background: #000; color: #FFF; }
button:disabled { opacity: 0.4; cursor: default; }
.sim { display: grid; grid-template-columns: 150px 1fr 90px 170px; gap: 8px; padding: 6px 0; border-bottom: 1px solid #F2F2F2; font-size: 13px; cursor: pointer; }
.sim:hover { background: #FAFAFA; }
.status { font-family: 'JetBrains Mono', monospace; font-size: 12px; }
.status.completed { color: #2E7D32; }
.status.failed { color: #C62828; }
.status.running, .status.preparing { color: #FF5722; }
</style>
