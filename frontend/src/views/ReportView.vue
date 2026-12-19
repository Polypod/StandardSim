<template>
  <div class="report-view">
    <header><span class="brand" @click="router.push('/')">STANDARDSIM</span><span class="mono">{{ reportId }}</span></header>
    <main>
      <p class="hint">Report of an earlier feed simulation (before the meeting engine), read-only.</p>
      <p v-if="error" class="error">{{ error }}</p>
      <article v-html="html"></article>
    </main>
  </div>
</template>

<script setup>
import { ref, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { getReport } from '../api/report'
import { renderMarkdown } from '../utils/markdown'

const props = defineProps({ reportId: String })
const router = useRouter()
const html = ref('')
const error = ref('')

onMounted(async () => {
  try { html.value = renderMarkdown((await getReport(props.reportId)).data.markdown_content) } catch (e) { error.value = e.message }
})
</script>

<style scoped>
.report-view { min-height: 100vh; background: #FAFAFA; font-family: 'Space Grotesk', system-ui, sans-serif; }
header { display: flex; justify-content: space-between; padding: 16px 20px; background: #FFF; border-bottom: 1px solid #EAEAEA; }
.brand { font-family: 'JetBrains Mono', monospace; font-weight: 800; cursor: pointer; }
.mono { font-family: 'JetBrains Mono', monospace; font-size: 13px; }
main { max-width: 900px; margin: 0 auto; padding: 24px; background: #FFF; }
.hint { color: #888; font-size: 12px; } .error { color: #C62828; }
article :deep(p) { line-height: 1.6; } article :deep(table) { border-collapse: collapse; } article :deep(td), article :deep(th) { border: 1px solid #EEE; padding: 4px 8px; }
</style>
