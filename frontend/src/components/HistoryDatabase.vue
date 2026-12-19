<template>
  <section class="history">
    <div class="section-header"><div class="line"></div><span>Simulation Records</span><div class="line"></div></div>
    <p v-if="loading" class="hint">Loading…</p>
    <p v-else-if="error" class="error">{{ error }}</p>
    <p v-else-if="!records.length" class="hint">No simulations yet.</p>
    <div class="cards">
      <div v-for="r in records" :key="r.report_id || r.simulation_id" class="card" @click="open(r)">
        <div class="top">
          <span class="kind" :class="r.kind">{{ r.kind === 'meeting' ? 'meeting' : 'earlier report' }}</span>
          <span class="status" :class="r.status">{{ r.status }}</span>
        </div>
        <div class="title">{{ r.title || r.simulation_id }}</div>
        <div class="meta">{{ r.project_name || r.simulation_id }} · {{ (r.created_at || '').slice(0, 16).replace('T', ' ') }}</div>
      </div>
    </div>
    <p class="hint">Earlier feed simulations (before the meeting engine) keep their reports, read-only.</p>
  </section>
</template>

<script setup>
import { ref, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import service from '../api/index'

const router = useRouter()
const records = ref([])
const loading = ref(true)
const error = ref('')

const open = (r) => r.kind === 'meeting'
  ? router.push({ name: 'Meeting', params: { simulationId: r.simulation_id } })
  : router.push({ name: 'Report', params: { reportId: r.report_id } })

onMounted(async () => {
  try { records.value = (await service.get('/api/meeting/history')).data } catch (e) { error.value = e.message }
  loading.value = false
})
</script>

<style scoped>
.history { max-width: 1200px; margin: 40px auto; padding: 0 20px; font-family: 'Space Grotesk', system-ui, sans-serif; }
.section-header { display: flex; align-items: center; gap: 16px; margin-bottom: 20px; font-family: 'JetBrains Mono', monospace; font-size: 13px; color: #666; }
.line { flex: 1; height: 1px; background: #E5E5E5; }
.cards { display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); gap: 12px; }
.card { border: 1px solid #E5E5E5; background: #FFF; padding: 14px; cursor: pointer; }
.card:hover { border-color: #000; }
.top { display: flex; justify-content: space-between; font-family: 'JetBrains Mono', monospace; font-size: 11px; }
.kind.meeting { color: #000; } .kind.report { color: #888; }
.status.completed { color: #2E7D32; } .status.failed { color: #C62828; } .status.running, .status.preparing { color: #FF5722; }
.title { margin: 8px 0 4px; font-size: 14px; line-height: 1.4; }
.meta, .hint { color: #888; font-size: 12px; }
.error { color: #C62828; font-size: 13px; }
</style>
