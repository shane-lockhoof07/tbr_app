<script setup>
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import api from '../services/api'
import { useAuthStore } from '../stores/auth'
import { useBooksStore } from '../stores/books'
import { useLibraryStore } from '../stores/library'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const books = useBooksStore()
const digital = useLibraryStore()

const username = ref('')
const password = ref('')
const busy = ref(false)
const error = ref(route.query.expired ? 'Your session ended. Please sign in again.' : null)

// Only follow in-app paths after login, never an absolute URL someone put in
// the link (an open redirect).
function safeNext() {
  const next = route.query.next
  return typeof next === 'string' && next.startsWith('/') && !next.startsWith('//') ? next : '/'
}

const demo = ref(null)
onMounted(async () => {
  try {
    const info = await api.demoInfo()
    if (info.enabled) demo.value = info
  } catch {
    // Not the demo, or the API is down; the form works either way.
  }
})

function useAccount(a) {
  username.value = a.username
  password.value = a.password
  submit()
}

async function submit() {
  if (!username.value || !password.value) return
  busy.value = true
  error.value = null
  try {
    await auth.login(username.value, password.value)
    books.reset()
    digital.reset()
    router.replace(safeNext())
  } catch (e) {
    error.value = e.status === 429 ? e.message : e.status ? 'Invalid username or password' : e.message
    password.value = ''
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="h-full flex items-center justify-center p-4">
    <form
      class="w-full max-w-sm rounded-xl p-6 border"
      style="background: var(--panel); border-color: var(--edge)"
      @submit.prevent="submit"
    >
      <div class="text-center mb-6">
        <div class="text-4xl mb-2" aria-hidden="true">📚</div>
        <h1 class="text-xl font-bold" style="color: var(--ink)">TBR Books</h1>
        <p class="text-sm mt-1" style="color: var(--ink-soft)">Sign in to your shelves</p>
      </div>

      <label class="block text-sm mb-1" style="color: var(--ink-soft)" for="username">Username</label>
      <input
        id="username"
        v-model="username"
        autocomplete="username"
        autocapitalize="none"
        spellcheck="false"
        required
        class="w-full mb-4 px-3 py-2 rounded-lg border bg-transparent focus:outline-none focus:ring-2"
        style="border-color: var(--edge); color: var(--ink)"
      />

      <label class="block text-sm mb-1" style="color: var(--ink-soft)" for="password">Password</label>
      <input
        id="password"
        v-model="password"
        type="password"
        autocomplete="current-password"
        required
        class="w-full mb-4 px-3 py-2 rounded-lg border bg-transparent focus:outline-none focus:ring-2"
        style="border-color: var(--edge); color: var(--ink)"
      />

      <p
        v-if="error"
        role="alert"
        class="mb-4 text-sm rounded-lg px-3 py-2 border"
        style="background: var(--danger-bg); border-color: var(--danger-edge); color: var(--danger-ink)"
      >
        {{ error }}
      </p>

      <button
        type="submit"
        :disabled="busy"
        class="w-full py-2.5 rounded-lg font-semibold border disabled:opacity-50"
        style="background: var(--panel-strong); border-color: var(--edge); color: var(--ink)"
      >
        {{ busy ? 'Signing in…' : 'Sign in' }}
      </button>

      <div v-if="demo" class="mt-6 pt-5 border-t" style="border-color: var(--edge)">
        <p class="text-sm font-semibold mb-1" style="color: var(--ink)">This is a demo</p>
        <p class="text-xs mb-3" style="color: var(--ink-soft)">
          Everything is made up and resets every night. Pick someone to be:
        </p>
        <button
          v-for="a in demo.accounts"
          :key="a.username"
          type="button"
          class="w-full text-left mb-2 rounded-lg px-3 py-2 border hover:bg-black/10"
          style="border-color: var(--edge); color: var(--ink)"
          :disabled="busy"
          @click="useAccount(a)"
        >
          <span class="font-medium">{{ a.display_name }}</span>
          <span class="text-xs ml-1" style="color: var(--ink-soft)">· {{ a.role }}</span>
          <span class="block text-xs" style="color: var(--ink-soft)">{{ a.about }}</span>
        </button>
      </div>
    </form>
  </div>
</template>
