<script setup>
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import AdminAI from '../components/AdminAI.vue'
import UpdatePanel from '../components/UpdatePanel.vue'
import api from '../services/api'
import { useAuthStore } from '../stores/auth'

const router = useRouter()
const auth = useAuthStore()

const tab = ref('users')
const users = ref([])
const error = ref(null)
const draft = ref({ username: '', display_name: '', role: 'member', password: '' })

const events = ref([])
const nextBefore = ref(null)

const ROLES = [
  { value: 'admin', label: 'Admin', help: 'Manages users and settings. Has a library.' },
  { value: 'member', label: 'Member', help: 'Has a library and can share it.' },
  { value: 'viewer', label: 'Viewer', help: 'No library; reads what is shared with them.' },
]

async function loadUsers() {
  users.value = await api.listUsers()
}

async function guard(fn) {
  error.value = null
  try {
    await fn()
  } catch (e) {
    error.value = e.message
  }
}

const create = () =>
  guard(async () => {
    await api.createUser({ ...draft.value })
    draft.value = { username: '', display_name: '', role: 'member', password: '' }
    await loadUsers()
  })

const setRole = (u, role) => guard(async () => { await api.updateUser(u.id, { role }); await loadUsers() })
const setActive = (u, active) => guard(async () => { await api.updateUser(u.id, { is_active: active }); await loadUsers() })

const reset = (u) =>
  guard(async () => {
    const pw = prompt(`New password for ${u.display_name} (10+ characters). They will be signed out everywhere.`)
    if (!pw) return
    await api.resetPassword(u.id, pw)
  })

async function loadAudit(more = false) {
  const page = await api.auditLog({ before: more ? nextBefore.value : undefined })
  events.value = more ? [...events.value, ...page.events] : page.events
  nextBefore.value = page.next_before
}

function when(iso) {
  return iso ? new Date(iso).toLocaleString() : '—'
}

onMounted(loadUsers)

const field = 'px-3 py-2 rounded-lg border bg-transparent focus:outline-none focus:ring-2'
const button = 'px-3 py-1.5 rounded-lg text-sm font-medium border disabled:opacity-50'
</script>

<template>
  <div class="h-full overflow-y-auto">
    <div class="max-w-4xl mx-auto p-4 sm:p-6 space-y-5" style="color: var(--ink)">
      <button class="text-sm underline" style="color: var(--ink-soft)" @click="router.push('/')">‹ Back to shelves</button>
      <header class="flex items-end justify-between gap-4 flex-wrap">
        <div>
          <h1 class="text-2xl font-bold">Administration</h1>
          <p class="text-sm" style="color: var(--ink-soft)">
            Accounts and the security log. Admins cannot read other people's books from here.
          </p>
        </div>
        <div class="flex rounded-lg p-1" style="background: rgba(0, 0, 0, 0.28)">
          <button
            v-for="t in [['users', 'Users'], ['ai', 'AI'], ['audit', 'Audit log'], ['update', 'Updates']]"
            :key="t[0]"
            class="px-3 py-1 rounded-md text-sm font-medium"
            :style="{ background: tab === t[0] ? 'var(--panel-strong)' : 'transparent' }"
            @click="tab = t[0]; t[0] === 'audit' && loadAudit()"
          >
            {{ t[1] }}
          </button>
        </div>
      </header>

      <p v-if="error" role="alert" class="text-sm rounded-lg px-3 py-2 border" style="background: var(--danger-bg); border-color: var(--danger-edge); color: var(--danger-ink)">
        {{ error }}
      </p>

      <template v-if="tab === 'users'">
        <div class="rounded-xl border overflow-x-auto" style="background: var(--panel); border-color: var(--edge)">
          <table class="w-full text-sm">
            <thead style="color: var(--ink-soft)">
              <tr class="text-left">
                <th class="p-3">User</th><th class="p-3">Role</th><th class="p-3">Last sign-in</th><th class="p-3">Status</th><th class="p-3"></th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="u in users" :key="u.id" class="border-t" style="border-color: var(--edge)" :style="{ opacity: u.is_active ? 1 : 0.55 }">
                <td class="p-3">
                  <div class="font-medium">{{ u.display_name }}<span v-if="u.id === auth.user?.id" class="text-xs" style="color: var(--ink-soft)"> (you)</span></div>
                  <div class="text-xs" style="color: var(--ink-soft)">@{{ u.username }}</div>
                </td>
                <td class="p-3">
                  <select :value="u.role" class="bg-transparent border rounded px-2 py-1" style="border-color: var(--edge)" @change="setRole(u, $event.target.value)">
                    <option v-for="r in ROLES" :key="r.value" :value="r.value" style="color: #000">{{ r.label }}</option>
                  </select>
                </td>
                <td class="p-3 whitespace-nowrap">{{ when(u.last_login_at) }}</td>
                <td class="p-3">{{ u.is_active ? 'Active' : 'Disabled' }}</td>
                <td class="p-3 whitespace-nowrap text-right space-x-2">
                  <button :class="button" style="border-color: var(--edge)" @click="reset(u)">Reset password</button>
                  <button :class="button" style="border-color: var(--edge)" @click="setActive(u, !u.is_active)">{{ u.is_active ? 'Disable' : 'Enable' }}</button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <form class="rounded-xl p-5 border grid gap-3 sm:grid-cols-2" style="background: var(--panel); border-color: var(--edge)" @submit.prevent="create">
          <h2 class="font-semibold sm:col-span-2">Add a user</h2>
          <input v-model="draft.username" placeholder="username" autocapitalize="none" :class="field" style="border-color: var(--edge); color: var(--ink)" />
          <input v-model="draft.display_name" placeholder="Display name" :class="field" style="border-color: var(--edge); color: var(--ink)" />
          <select v-model="draft.role" :class="field" style="border-color: var(--edge); color: var(--ink)">
            <option v-for="r in ROLES" :key="r.value" :value="r.value" style="color: #000">{{ r.label }} — {{ r.help }}</option>
          </select>
          <input v-model="draft.password" type="password" autocomplete="new-password" placeholder="Initial password (10+ characters)" :class="field" style="border-color: var(--edge); color: var(--ink)" />
          <div class="sm:col-span-2">
            <button :class="button" style="background: var(--panel-strong); border-color: var(--edge)" :disabled="!draft.username || !draft.display_name || !draft.password">Create user</button>
          </div>
        </form>
      </template>

      <AdminAI v-else-if="tab === 'ai'" />

      <UpdatePanel v-else-if="tab === 'update'" />

      <template v-else>
        <div class="rounded-xl border overflow-x-auto" style="background: var(--panel); border-color: var(--edge)">
          <table class="w-full text-sm">
            <thead style="color: var(--ink-soft)">
              <tr class="text-left"><th class="p-3">When</th><th class="p-3">Who</th><th class="p-3">What</th><th class="p-3">Target</th><th class="p-3">From</th></tr>
            </thead>
            <tbody>
              <tr v-for="e in events" :key="e.id" class="border-t align-top" style="border-color: var(--edge)">
                <td class="p-3 whitespace-nowrap">{{ when(e.at) }}</td>
                <td class="p-3">{{ e.actor_username ?? e.detail?.username ?? '—' }}</td>
                <td class="p-3">
                  <span :style="{ color: e.success ? 'var(--ink)' : 'var(--danger-ink)' }">{{ e.action }}</span>
                </td>
                <td class="p-3 text-xs" style="color: var(--ink-soft)">{{ e.target_type ? `${e.target_type} ${e.target_id?.slice(0, 8)}` : '' }}</td>
                <td class="p-3 text-xs" style="color: var(--ink-soft)">{{ e.ip ?? '' }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <button v-if="nextBefore" :class="button" style="border-color: var(--edge)" @click="loadAudit(true)">Older events</button>
      </template>
    </div>
  </div>
</template>
