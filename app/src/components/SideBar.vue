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
  { key: 'tbr', label: 'To Be Read', icon: 'M4 5.5A2.5 2.5 0 0 1 6.5 3H20v15H6.5A2.5 2.5 0 0 0 4 20.5zM4 20.5A.5.5 0 0 0 4.5 21H20v-3', countKey: 'unread' },
  { key: 'library', label: 'My Library', icon: 'M20 6 9 17l-5-5', countKey: 'read' },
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
        class="font-display text-xl font-semibold truncate"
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
          store.shelf === item.key ? 'brass-button font-semibold' : 'hover:bg-black/20',
        ]"
        :aria-current="store.shelf === item.key ? 'page' : undefined"
        :title="store.sidebarOpen ? undefined : item.label"
        @click="store.setShelf(item.key)"
      >
        <svg class="w-[18px] h-[18px] flex-shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path :d="item.icon" /></svg>
        <template v-if="store.sidebarOpen">
          <span class="flex-1 truncate text-sm">{{ item.label }}</span>
          <span
            class="text-xs tabular-nums"
            :style="store.shelf === item.key ? undefined : { color: 'var(--ink-soft)' }"
          >
            {{ store.counts[item.countKey] }}
          </span>
        </template>
      </button>
      <button
        type="button"
        class="w-full flex items-center gap-3 rounded-lg px-2.5 py-2.5 hover:bg-black/20 transition-colors text-left"
        :title="store.sidebarOpen ? undefined : 'Reading wrapped'"
        @click="router.push('/wrapped')"
      >
        <svg class="w-[18px] h-[18px] flex-shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 21h16M6 17v-5M12 17V4M18 17V9" /></svg>
        <span v-if="store.sidebarOpen" class="flex-1 truncate text-sm">Reading wrapped</span>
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
        <svg class="w-[18px] h-[18px] flex-shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3 4.5 6v5.5c0 4.6 3.1 7.9 7.500 9.500 4.400-1.600 7.500-4.900 7.500-9.500V6z" /></svg>
        <span v-if="store.sidebarOpen" class="truncate">Administration</span>
      </button>
      <button
        type="button"
        class="w-full flex items-center gap-3 rounded-lg px-2.5 py-2 hover:bg-black/20 text-left text-sm"
        style="color: var(--ink)"
        :title="store.sidebarOpen ? undefined : 'Account'"
        @click="router.push('/account')"
      >
        <svg class="w-[18px] h-[18px] flex-shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="8" r="4" /><path d="M4 21c0-4 3.600-6 8-6s8 2 8 6" /></svg>
        <span v-if="store.sidebarOpen" class="truncate">{{ auth.user?.display_name }}</span>
      </button>
    </nav>
  </aside>
</template>
