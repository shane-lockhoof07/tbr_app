<script setup>
import { computed } from 'vue'
import { useRouter } from 'vue-router'

import { useAuthStore } from '../stores/auth'
import { useBooksStore } from '../stores/books'

const store = useBooksStore()
const auth = useAuthStore()
const router = useRouter()

const libraryLabel = computed(() => {
  if (!auth.library) return 'Shared Books'
  return auth.isOwnLibrary ? 'My Books' : `${auth.library.display_name}'s Books`
})

function switchLibrary(id) {
  if (id === auth.libraryId) return
  auth.setLibrary(id)
  store.reset()
  store.fetchBooks()
}

const shelves = [
  { key: 'tbr', label: 'To Be Read', icon: '📚', countKey: 'unread' },
  { key: 'library', label: 'My Library', icon: '📖', countKey: 'read' },
]
</script>

<template>
  <aside
    class="case-frame flex-shrink-0 flex flex-col transition-[width] duration-200 ease-out"
    :style="{
      /* Explicit width rather than a Tailwind class: v4 only emits utilities it
         finds by scanning source, and a stale scan silently drops them. */
      width: store.sidebarOpen ? '14rem' : '3.5rem',
    }"
  >
    <div class="flex items-center gap-2 px-3 h-14 flex-shrink-0">
      <button
        type="button"
        class="w-8 h-8 flex items-center justify-center rounded-lg hover:bg-black/25 transition-colors flex-shrink-0"
        :title="store.sidebarOpen ? 'Collapse sidebar' : 'Expand sidebar'"
        :aria-expanded="store.sidebarOpen"
        aria-label="Toggle sidebar"
        @click="store.toggleSidebar()"
      >
        <span class="text-lg leading-none" style="color: var(--ink)">
          {{ store.sidebarOpen ? '‹‹' : '››' }}
        </span>
      </button>
      <span
        v-if="store.sidebarOpen"
        class="font-semibold truncate"
        style="color: var(--ink)"
      >
        {{ libraryLabel }}
      </span>
    </div>

    <nav class="flex-1 px-2 space-y-1">
      <button
        v-for="item in shelves"
        :key="item.key"
        type="button"
        :class="[
          'w-full flex items-center gap-3 rounded-lg px-2.5 py-2.5 transition-colors text-left',
          store.shelf === item.key ? 'font-semibold' : 'hover:bg-black/20',
        ]"
        :style="{
          color: 'var(--ink)',
          background: store.shelf === item.key ? 'rgba(0, 0, 0, 0.32)' : 'transparent',
          boxShadow:
            store.shelf === item.key ? 'inset 0 1px 3px rgba(0, 0, 0, 0.5)' : 'none',
        }"
        :title="store.sidebarOpen ? undefined : item.label"
        @click="store.setShelf(item.key)"
      >
        <span class="text-lg leading-none flex-shrink-0">{{ item.icon }}</span>
        <template v-if="store.sidebarOpen">
          <span class="flex-1 truncate text-sm">{{ item.label }}</span>
          <span class="text-xs tabular-nums" style="color: var(--ink-soft)">
            {{ store.counts[item.countKey] }}
          </span>
        </template>
      </button>
    </nav>

    <!-- Libraries: your own plus any shared with you (read-only). -->
    <div v-if="store.sidebarOpen && auth.libraries.length > 1" class="px-3 pb-2">
      <label class="block text-[11px] uppercase tracking-wide mb-1" style="color: var(--ink-soft)">
        Library
      </label>
      <select
        :value="auth.libraryId"
        class="w-full rounded-lg px-2 py-1.5 text-sm border bg-transparent"
        style="border-color: var(--edge); color: var(--ink)"
        @change="switchLibrary($event.target.value)"
      >
        <option v-for="lib in auth.libraries" :key="lib.owner_id" :value="lib.owner_id" style="color: #000">
          {{ lib.display_name }}{{ lib.can_edit ? '' : ' (read-only)' }}
        </option>
      </select>
    </div>

    <div v-if="store.sidebarOpen" class="px-3 pb-2 text-xs" style="color: var(--ink-soft)">
      {{ store.counts.total }} books total
    </div>

    <nav class="px-2 pb-3 space-y-1">
      <button
        v-if="auth.isAdmin"
        type="button"
        class="w-full flex items-center gap-3 rounded-lg px-2.5 py-2 hover:bg-black/20 text-left text-sm"
        style="color: var(--ink)"
        :title="store.sidebarOpen ? undefined : 'Administration'"
        @click="router.push('/admin')"
      >
        <span class="text-lg leading-none flex-shrink-0">🛡️</span>
        <span v-if="store.sidebarOpen" class="truncate">Administration</span>
      </button>
      <button
        type="button"
        class="w-full flex items-center gap-3 rounded-lg px-2.5 py-2 hover:bg-black/20 text-left text-sm"
        style="color: var(--ink)"
        :title="store.sidebarOpen ? undefined : 'Account'"
        @click="router.push('/account')"
      >
        <span class="text-lg leading-none flex-shrink-0">👤</span>
        <span v-if="store.sidebarOpen" class="truncate">{{ auth.user?.display_name }}</span>
      </button>
    </nav>
  </aside>
</template>
