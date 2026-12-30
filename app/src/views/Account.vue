<script setup>
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import LibrarySettings from '../components/LibrarySettings.vue'
import MySettings from '../components/MySettings.vue'
import api from '../services/api'
import { useAuthStore } from '../stores/auth'
import { useBooksStore } from '../stores/books'
import { useLibraryStore } from '../stores/library'

const router = useRouter()
const auth = useAuthStore()
const books = useBooksStore()
const digital = useLibraryStore()

const shares = ref({ granted: [], received: [] })
const shareName = ref('')
const shareError = ref(null)

const pw = ref({ current: '', next: '', repeat: '' })
const pwMessage = ref(null)
const pwError = ref(null)

async function loadShares() {
  shares.value = await api.listShares()
}

async function addShare() {
  shareError.value = null
  try {
    await api.shareWith(shareName.value.trim())
    shareName.value = ''
    await loadShares()
  } catch (e) {
    shareError.value = e.message
  }
}

async function removeShare(viewerId) {
  await api.unshare(viewerId)
  await loadShares()
}

async function leave(ownerId) {
  await api.leaveShare(ownerId)
  await Promise.all([loadShares(), auth.load()])
}

async function changePassword() {
  pwMessage.value = pwError.value = null
  if (pw.value.next !== pw.value.repeat) {
    pwError.value = 'The new passwords do not match.'
    return
  }
  try {
    await api.changePassword(pw.value.current, pw.value.next)
    pw.value = { current: '', next: '', repeat: '' }
    pwMessage.value = 'Password changed. Your other devices have been signed out.'
  } catch (e) {
    pwError.value = e.message
  }
}

async function signOut(everywhere = false) {
  if (everywhere) {
    if (!confirm('Sign out on every device, including this one?')) return
    await api.logoutEverywhere()
    auth.forget()
  } else {
    await auth.logout()
  }
  books.reset()
  digital.reset()
  router.replace({ name: 'Login' })
}

onMounted(loadShares)

const field =
  'w-full px-3 py-2 rounded-lg border bg-transparent focus:outline-none focus:ring-2'
const button = 'px-4 py-2 rounded-lg text-sm font-medium border disabled:opacity-50'
</script>

<template>
  <div class="h-full overflow-y-auto">
    <div class="max-w-2xl mx-auto p-4 sm:p-6 space-y-6" style="color: var(--ink)">
      <div class="flex items-center justify-between">
        <button class="text-sm underline" style="color: var(--ink-soft)" @click="router.push('/')">
          ‹ Back to shelves
        </button>
        <button :class="button" style="border-color: var(--edge)" @click="signOut()">Sign out</button>
      </div>

      <header>
        <h1 class="text-2xl font-bold">{{ auth.user?.display_name }}</h1>
        <p class="text-sm" style="color: var(--ink-soft)">
          @{{ auth.user?.username }} · {{ auth.user?.role }}
        </p>
      </header>

      <section v-if="auth.canOwnBooks" class="rounded-xl p-5 border" style="background: var(--panel); border-color: var(--edge)">
        <h2 class="font-semibold mb-1">Who can see my library</h2>
        <p class="text-sm mb-3" style="color: var(--ink-soft)">
          People you add here can browse your shelves but cannot change anything.
        </p>
        <ul class="mb-3 divide-y" style="border-color: var(--edge)">
          <li v-for="s in shares.granted" :key="s.user_id" class="flex items-center justify-between py-2">
            <span>{{ s.display_name }} <span class="text-xs" style="color: var(--ink-soft)">@{{ s.username }}</span></span>
            <button class="text-sm underline" style="color: var(--danger-ink)" @click="removeShare(s.user_id)">Remove</button>
          </li>
          <li v-if="!shares.granted.length" class="py-2 text-sm" style="color: var(--ink-soft)">Nobody yet.</li>
        </ul>
        <form class="flex gap-2" @submit.prevent="addShare">
          <input v-model="shareName" placeholder="Their username" autocapitalize="none" :class="field" style="border-color: var(--edge); color: var(--ink)" />
          <button :class="button" style="background: var(--panel-strong); border-color: var(--edge)" :disabled="!shareName.trim()">Share</button>
        </form>
        <p v-if="shareError" class="text-sm mt-2" style="color: var(--danger-ink)">{{ shareError }}</p>
      </section>

      <section v-if="shares.received.length" class="rounded-xl p-5 border" style="background: var(--panel); border-color: var(--edge)">
        <h2 class="font-semibold mb-3">Libraries shared with me</h2>
        <ul class="divide-y">
          <li v-for="s in shares.received" :key="s.user_id" class="flex items-center justify-between py-2">
            <span>{{ s.display_name }}</span>
            <button class="text-sm underline" style="color: var(--ink-soft)" @click="leave(s.user_id)">Stop seeing this</button>
          </li>
        </ul>
      </section>

      <MySettings />

      <LibrarySettings v-if="auth.canOwnBooks" />

      <section class="rounded-xl p-5 border" style="background: var(--panel); border-color: var(--edge)">
        <h2 class="font-semibold mb-3">Change password</h2>
        <form class="space-y-3" @submit.prevent="changePassword">
          <input v-model="pw.current" type="password" autocomplete="current-password" placeholder="Current password" :class="field" style="border-color: var(--edge); color: var(--ink)" />
          <input v-model="pw.next" type="password" autocomplete="new-password" placeholder="New password (10+ characters)" :class="field" style="border-color: var(--edge); color: var(--ink)" />
          <input v-model="pw.repeat" type="password" autocomplete="new-password" placeholder="Repeat new password" :class="field" style="border-color: var(--edge); color: var(--ink)" />
          <button :class="button" style="background: var(--panel-strong); border-color: var(--edge)" :disabled="!pw.current || !pw.next">Change password</button>
          <p v-if="pwMessage" class="text-sm" style="color: var(--ok-ink)">{{ pwMessage }}</p>
          <p v-if="pwError" class="text-sm" style="color: var(--danger-ink)">{{ pwError }}</p>
        </form>
      </section>

      <section class="rounded-xl p-5 border" style="background: var(--panel); border-color: var(--edge)">
        <h2 class="font-semibold mb-1">Sessions</h2>
        <p class="text-sm mb-3" style="color: var(--ink-soft)">
          Lost a phone, or signed in somewhere you shouldn't have?
        </p>
        <button :class="button" style="border-color: var(--danger-edge); color: var(--danger-ink)" @click="signOut(true)">
          Sign out everywhere
        </button>
      </section>
    </div>
  </div>
</template>
