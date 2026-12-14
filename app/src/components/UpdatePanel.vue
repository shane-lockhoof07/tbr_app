<!-- The running version, newer releases, and a button that installs them
     through an app-updater (github.com/shane-lockhoof07/updater). -->
<template>
  <div v-if="info" class="text-sm rounded-xl p-5 border" style="background: var(--panel); border-color: var(--edge)">
    <p v-if="error" role="alert" class="box bad mb-4">{{ error }}</p>

    <template v-if="running">
      <div class="box mb-4" role="status">
        Updating from {{ job.from }} to {{ job.to }}: <strong>{{ phase }}</strong>.
        <progress class="block w-full mt-3" />
      </div>
      <p>This page follows along. The app is away for a few seconds while the new version starts.</p>
    </template>

    <template v-else>
      <div v-if="result" class="box mb-4" :class="{ bad: result.bad }" role="status">
        {{ result.text }}
        <div v-for="r in result.bad ? job.reasons || [] : []" :key="r">Reason: {{ r }}</div>
        <div v-if="reload" class="mt-2"><button class="btn" @click="reloadPage">Load the new version of this page</button></div>
      </div>

      <p class="mb-3">
        Running <strong>{{ info.version }}</strong><template v-if="s && s.update_available">.
          <strong>{{ s.latest }}</strong> is available<template v-if="s.release_url">:
            <a class="underline" :href="s.release_url" target="_blank" rel="noopener noreferrer">what changed</a></template></template><template v-else-if="s && s.latest">, the newest release</template>.
      </p>

      <template v-if="s && s.can_update">
        <ul class="mb-4 pl-5 list-disc">
          <li v-if="info.backs_up">The database is backed up first.</li>
          <li v-if="s.schema_change"><strong>This release changes the database.</strong> If the update fails, the old version comes back but the database keeps the change.</li>
          <li>The app is away for a few seconds. If the new version isn't healthy, the old one is put back.</li>
        </ul>
        <button class="btn" :disabled="starting" @click="start">Update to {{ s.latest }}</button>
      </template>

      <template v-else-if="s && s.hold">
        <p class="mb-2">
          <strong>Updates are on hold</strong> until someone has looked at what went wrong<template v-if="!result || !result.bad">: {{ s.hold.reason }}</template>.
          A fixed release can be installed once the hold is lifted:
        </p>
        <pre class="update-command">kubectl -n app-updater exec deploy/app-updater -- /app-updater release-hold {{ s.app }}</pre>
      </template>

      <template v-else-if="s && s.update_available">
        <p>The button isn't available for this one:</p>
        <ul class="mb-3 pl-5 list-disc"><li v-for="w in s.why || []" :key="w">{{ w }}</li></ul>
      </template>

      <p v-if="info.unreachable" class="mb-3">
        The updater didn't answer, so this page can't tell whether there is a newer release. If an update is running, that can be normal for a moment.
      </p>

      <template v-if="!s || (s.manual_steps && !s.can_update && !s.hold)">
        <p class="mb-2">
          <template v-if="!s">New versions are listed under <a class="underline" :href="info.releases_url" target="_blank" rel="noopener noreferrer">Releases</a>. </template>
          <template v-if="info.command">{{ s ? "Read what changed, then run:" : "To update, run this with the version you want:" }}</template>
          <template v-else>To update, follow <a class="underline" :href="info.guide_url" target="_blank" rel="noopener noreferrer">the guide</a>.</template>
        </p>
        <pre v-if="info.command" class="update-command">{{ info.command }}</pre>
      </template>
      <p v-if="s && s.check_error" class="text-xs">Looking for new releases failed: {{ s.check_error }}</p>
    </template>
  </div>
  <p v-else-if="error" role="alert" class="box bad">{{ error }}</p>
  <p v-else>…</p>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref } from "vue";
import api from '../services/api'

const info = ref(null);
const error = ref("");
const starting = ref(false);
const sawRunning = ref(false);
let timer = null;
let gone = false;

const s = computed(() => info.value?.status || null);
const job = computed(() => s.value?.job || null);
const running = computed(() => !!job.value && job.value.phase !== "done");
const reload = computed(() => sawRunning.value && job.value?.outcome === "deployed");
const phase = computed(() => ({
  "backing-up": "backing up the database",
  changing: "starting the new version",
  watching: "running; watching it for a few minutes to be sure",
  "rolling-back": "something was wrong; putting the old version back",
}[job.value?.phase] || "waiting to start"));
const result = computed(() => {
  const j = job.value;
  if (!j || running.value) return null;
  if (j.outcome === "deployed") return { text: `Updated from ${j.from} to ${j.to}.` };
  if (j.outcome === "rolled-back") return { bad: true, text: `The update to ${j.to} didn't work, so ${j.from} was put back.` };
  if (j.outcome === "rollback-failed") return { bad: true, text: `The update to ${j.to} didn't work, and putting ${j.from} back failed too. Look at the Deployments.` };
  return { bad: true, text: `The update to ${j.to} didn't start. Nothing was changed.` };
});

async function load() {
  clearTimeout(timer);
  let again = 0;
  try {
    info.value = await api.updateStatus();
    error.value = "";
    if (running.value) {
      sawRunning.value = true;
      again = 5000;
    } else if (info.value.unreachable && sawRunning.value) {
      again = 5000;
    }
  } catch (e) {
    // While the app itself restarts, not getting an answer is expected.
    if (sawRunning.value && ![401, 403].includes(e.status)) again = 5000;
    else error.value = e.message;
  }
  if (again && !gone) timer = setTimeout(load, again);
}

async function start() {
  starting.value = true;
  try {
    await api.startUpdate(s.value.latest);
    sawRunning.value = true;
    await load();
  } catch (e) {
    const why = e.message;
    await load();
    error.value = why;
  } finally {
    starting.value = false;
  }
}

const reloadPage = () => window.location.reload();

onMounted(load);
onUnmounted(() => {
  gone = true;
  clearTimeout(timer);
});
</script>

<style scoped>
.update-command {
  font-size: 13px;
  padding: 10px 12px;
  overflow-x: auto;
  border-radius: 8px;
  background: rgba(128, 128, 128, 0.15);
}
.box {
  padding: 10px 12px;
  border: 1px solid var(--edge);
  border-radius: 8px;
  background: var(--panel-strong);
}
.box.bad {
  background: var(--danger-bg);
  border-color: var(--danger-edge);
  color: var(--danger-ink);
}
.btn {
  padding: 6px 12px;
  border: 1px solid var(--edge);
  border-radius: 8px;
  font-weight: 500;
  background: var(--panel-strong);
}
.btn:disabled {
  opacity: 0.5;
}
</style>
