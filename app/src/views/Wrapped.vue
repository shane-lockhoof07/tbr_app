<script setup>
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import BookCover from '../components/BookCover.vue'
import WrappedBars from '../components/WrappedBars.vue'
import api from '../services/api'
import { useAuthStore } from '../stores/auth'
import { displayTitle } from '../utils/title'
import { booksPerYear, undatedCount, yearInBooks } from '../utils/wrapped'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()

const books = ref(null)
const error = ref(null)
const yearsRef = ref(null)

async function load() {
  error.value = null
  try {
    const data = await api.listBooks({ filter: 'read', owner: auth.libraryId || undefined })
    books.value = data.books
  } catch (e) {
    error.value = e.message
  }
}
onMounted(load)

const years = computed(() => booksPerYear(books.value ?? []))
const undated = computed(() => undatedCount(books.value ?? []))
const mostInAYear = computed(() => Math.max(1, ...years.value.map((y) => y.count)))

// The year lives in the address, so it survives a reload. Without one (or with
// one that has no books) it is the latest year there is something to show for.
const year = computed(() => {
  const asked = years.value.find((y) => y.count && String(y.year) === route.query.year)
  return (asked ?? years.value.at(-1))?.year
})
const stats = computed(() => yearInBooks(books.value ?? [], year.value))
const soFar = computed(() => year.value === new Date().getFullYear())

function showYear(value) {
  router.replace({ query: { ...route.query, year: value } })
}

// Many years scroll sideways; start at the latest, not the oldest.
watch(years, async () => {
  await nextTick()
  if (yearsRef.value) yearsRef.value.scrollLeft = yearsRef.value.scrollWidth
})

const heading = computed(() =>
  auth.library && !auth.isOwnLibrary
    ? `${auth.library.display_name}'s reading wrapped`
    : 'Reading wrapped'
)

const MONTHS = Array.from({ length: 12 }, (_, m) => {
  const date = new Date(2000, m, 1)
  return {
    initial: date.toLocaleDateString(undefined, { month: 'narrow' }),
    name: date.toLocaleDateString(undefined, { month: 'long' }),
  }
})
const mostInAMonth = computed(() => Math.max(1, ...stats.value.months))

const formats = computed(() => [
  { label: '📖 Read', count: stats.value.formats.read },
  { label: '🎧 Listened', count: stats.value.formats.listened },
  { label: '📖🎧 Read and listened', count: stats.value.formats.both },
])

const plural = (n) => (n === 1 ? '1 book' : `${n.toLocaleString()} books`)

const card = 'rounded-xl p-4 sm:p-5 border min-w-0'
const cardStyle = 'background: var(--panel); border-color: var(--edge)'
</script>

<template>
  <div class="h-full overflow-y-auto">
    <div class="max-w-3xl mx-auto p-4 sm:p-6 space-y-4 sm:space-y-6" style="color: var(--ink)">
      <button class="text-sm underline" style="color: var(--ink-soft)" @click="router.push('/')">
        ‹ Back to shelves
      </button>

      <h1 class="font-display text-2xl sm:text-3xl font-medium">{{ heading }}</h1>

      <div v-if="error" class="text-center py-12">
        <p class="font-medium" style="color: var(--danger-ink)">{{ error }}</p>
        <button
          class="mt-4 px-4 py-2 rounded-lg text-sm border"
          style="background: var(--panel-strong); border-color: var(--edge)"
          @click="load"
        >
          Try again
        </button>
      </div>

      <p v-else-if="!books" class="text-center py-12" style="color: var(--ink-soft)">Loading…</p>

      <p v-else-if="!years.length" class="text-center py-12" style="color: var(--ink-soft)">
        Nothing to wrap up yet. A book counts in the year it is marked as read or listened to.
      </p>

      <template v-else>
        <section :class="card" :style="cardStyle">
          <h2 class="font-semibold mb-3">Books per year</h2>
          <!-- Both the progress over time and the way to choose a year. -->
          <div ref="yearsRef" class="flex gap-1 overflow-x-auto pb-1">
            <button
              v-for="y in years"
              :key="y.year"
              type="button"
              class="flex flex-col items-center rounded-lg px-2 py-1.5 min-w-[3.25rem] text-sm enabled:hover:bg-black/20 focus:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-amber-300/60"
              :disabled="!y.count"
              :aria-pressed="y.year === year"
              :aria-label="`${y.year}: ${plural(y.count)}`"
              @click="showYear(y.year)"
            >
              <span class="h-24 flex flex-col justify-end items-center">
                <span class="tabular-nums">{{ y.count }}</span>
                <span
                  class="wrapped-bar w-6 rounded-t"
                  :class="{ 'is-quiet': y.year !== year }"
                  :style="{ height: `${(y.count / mostInAYear) * 72}px` }"
                ></span>
              </span>
              <span
                class="mt-1 tabular-nums"
                :class="{ 'font-semibold underline underline-offset-4': y.year === year }"
                :style="{ color: y.year === year ? 'var(--ink)' : 'var(--ink-soft)' }"
              >
                {{ y.year }}
              </span>
            </button>
          </div>
        </section>

        <section :class="card" :style="cardStyle" aria-live="polite">
          <p style="color: var(--ink-soft)">{{ year }}{{ soFar ? ' so far' : '' }}</p>
          <p class="text-5xl font-semibold leading-tight">{{ plural(stats.total) }}</p>
          <dl class="mt-4 grid grid-cols-1 sm:grid-cols-3 gap-4">
            <div v-if="stats.pagedCount">
              <dt class="text-sm" style="color: var(--ink-soft)">Pages</dt>
              <dd class="text-xl font-semibold">{{ stats.pages.toLocaleString() }}</dd>
              <dd v-if="stats.pagedCount < stats.total" class="text-xs" style="color: var(--ink-soft)">
                in the {{ plural(stats.pagedCount) }} with a page count
              </dd>
            </div>
            <div v-if="stats.longest" class="min-w-0">
              <dt class="text-sm" style="color: var(--ink-soft)">Longest book</dt>
              <dd class="text-xl font-semibold line-clamp-2">{{ displayTitle(stats.longest) }}</dd>
              <dd class="text-xs" style="color: var(--ink-soft)">
                {{ stats.longest.page_count.toLocaleString() }} pages
              </dd>
            </div>
            <div v-if="stats.ratedCount">
              <dt class="text-sm" style="color: var(--ink-soft)">Average rating</dt>
              <dd class="text-xl font-semibold">{{ Number(stats.averageRating.toFixed(1)) }}/10</dd>
              <dd class="text-xs" style="color: var(--ink-soft)">{{ plural(stats.ratedCount) }} rated</dd>
            </div>
          </dl>
        </section>

        <section :class="card" :style="cardStyle">
          <h2 class="font-semibold mb-3">Month by month</h2>
          <ol class="flex">
            <li
              v-for="(count, m) in stats.months"
              :key="m"
              class="flex-1 min-w-0 flex flex-col items-center text-sm"
              :title="`${MONTHS[m].name}: ${plural(count)}`"
            >
              <span class="h-24 w-full flex flex-col justify-end items-center" aria-hidden="true">
                <span v-if="count" class="tabular-nums">{{ count }}</span>
                <span
                  class="wrapped-bar w-3/5 max-w-6 rounded-t"
                  :style="{ height: `${(count / mostInAMonth) * 72}px` }"
                ></span>
              </span>
              <span class="mt-1" style="color: var(--ink-soft)" aria-hidden="true">
                {{ MONTHS[m].initial }}
              </span>
              <span class="sr-only">{{ MONTHS[m].name }}: {{ plural(count) }}</span>
            </li>
          </ol>
        </section>

        <div class="grid sm:grid-cols-2 gap-4 sm:gap-6 items-start">
          <section :class="card" :style="cardStyle">
            <h2 class="font-semibold mb-3">Top genres</h2>
            <WrappedBars :rows="stats.genres" />
          </section>

          <div class="space-y-4 sm:space-y-6 min-w-0">
            <section :class="card" :style="cardStyle">
              <h2 class="font-semibold mb-3">Read or listened</h2>
              <WrappedBars :rows="formats" />
            </section>

            <section v-if="stats.authors.length" :class="card" :style="cardStyle">
              <h2 class="font-semibold mb-3">Authors you came back to</h2>
              <WrappedBars :rows="stats.authors" />
            </section>
          </div>
        </div>

        <section v-if="stats.favourites.length" :class="card" :style="cardStyle">
          <h2 class="font-semibold mb-3">Highest rated</h2>
          <ol class="grid grid-cols-3 sm:grid-cols-5 gap-3 sm:gap-4">
            <li v-for="b in stats.favourites" :key="b.id" class="min-w-0">
              <div class="book-cover book-standing aspect-[2/3]"><BookCover :book="b" /></div>
              <p class="mt-2 text-sm leading-snug line-clamp-2">{{ displayTitle(b) }}</p>
              <p class="text-xs" style="color: var(--ink-soft)">★ {{ b.rating }}/10</p>
            </li>
          </ol>
        </section>

        <p v-if="undated" class="text-sm" style="color: var(--ink-soft)">
          Not counted: {{ plural(undated) }} finished without a date.
        </p>
      </template>
    </div>
  </div>
</template>
