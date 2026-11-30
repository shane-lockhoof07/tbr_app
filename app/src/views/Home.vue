<script setup>
import { computed, nextTick, onMounted, onUnmounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import BookDialog from '../components/BookDialog.vue'
import BookGrid from '../components/BookGrid.vue'
import BookList from '../components/BookList.vue'
import SeriesSections from '../components/SeriesSections.vue'
import SideBar from '../components/SideBar.vue'
import { useAuthStore } from '../stores/auth'
import { useBooksStore } from '../stores/books'

const auth = useAuthStore()
const route = useRoute()
const router = useRouter()
const store = useBooksStore()

const gridRef = ref(null)
const listRef = ref(null)
const contentRef = ref(null)
const contentWidth = ref(0)
const searchInput = ref('')
let searchTimer = null
let observer = null

const SORTS = [
  { value: 'date_added_desc', label: 'Recently added' },
  { value: 'date_added_asc', label: 'Oldest first' },
  { value: 'title_asc', label: 'Title A–Z' },
  { value: 'title_desc', label: 'Title Z–A' },
  { value: 'author', label: 'Author' },
  { value: 'genre', label: 'Genre' },
  { value: 'series', label: 'Series' },
  { value: 'length_asc', label: 'Length — shortest' },
  { value: 'length_desc', label: 'Length — longest' },
]

// Only meaningful on the library shelf, where every book is finished; on the
// TBR shelf every book would land in the same bucket.
const LIBRARY_SORTS = [
  { value: 'rating_desc', label: 'Rating — highest' },
  { value: 'rating_asc', label: 'Rating — lowest' },
  { value: 'format', label: 'Format — read / listened' },
]

const sortOptions = computed(() =>
  store.shelf === 'library' ? [...SORTS, ...LIBRARY_SORTS] : SORTS
)

const heading = computed(() => {
  const shelf = store.shelf === 'library' ? 'Library' : 'To Be Read'
  if (!auth.library) return shelf
  if (auth.isOwnLibrary) return store.shelf === 'library' ? 'My Library' : shelf
  return `${auth.library.display_name}'s ${shelf}`
})
const subheading = computed(() =>
  store.shelf === 'library'
    ? 'Books you have finished'
    : 'Books you want to read next'
)

// Identifies the current result set. Changing it remounts the scroller, which
// clears recycled item views left over from a differently-sized list.
const viewKey = computed(
  () =>
    `${store.shelf}|${store.sortKey}|${store.needsReviewOnly}|${store.searchQuery}`
)

onMounted(() => {
  store.fetchBooks()
  // Track the content column's width so the grid recomputes its column count
  // when the sidebar collapses, not only when the window resizes.
  if (contentRef.value && typeof ResizeObserver !== 'undefined') {
    observer = new ResizeObserver(([entry]) => {
      contentWidth.value = entry.contentRect.width
    })
    observer.observe(contentRef.value)
  }
})

onUnmounted(() => {
  observer?.disconnect()
  clearTimeout(searchTimer)
})

// Clicking a book opens a dialog rather than navigating. The id lives in the
// query string so the dialog survives a reload and the back button closes it.
const openBookId = computed(() => route.query.book ?? null)

function openBook(id) {
  router.push({ query: { ...route.query, book: id } })
}

function closeBook() {
  const query = { ...route.query }
  delete query.book
  router.replace({ query })
}

// Shelf actions. Toggling read or listened moves a book between shelves, so the
// store refetches; the error surfaces in the same banner as a failed load.
async function toggleRead(book) {
  try {
    await store.updateBook(book.id, { is_read: !book.is_read })
  } catch (e) {
    store.error = e.message
  }
}

async function toggleListened(book) {
  try {
    await store.updateBook(book.id, { is_listened: !book.is_listened })
  } catch (e) {
    store.error = e.message
  }
}

async function removeBook(book) {
  if (!confirm(`Remove “${book.title}”? This cannot be undone.`)) return
  try {
    await store.deleteBook(book.id)
  } catch (e) {
    store.error = e.message
  }
}

// Scroll to the top *before* the data swaps. Letting a long list reorder under
// a scrolled viewport looks like everything jumps at once (spec 5.3).
async function withScrollReset(action) {
  gridRef.value?.scrollToTop()
  listRef.value?.scrollToTop()
  await nextTick()
  await action()
}

const setSort = (event) => withScrollReset(() => store.setSortKey(event.target.value))
const toggleGrouping = () => withScrollReset(() => store.toggleGroupBySeries())
const toggleNeedsReview = () =>
  withScrollReset(() => store.setNeedsReviewOnly(!store.needsReviewOnly))

function onSearchInput(event) {
  searchInput.value = event.target.value
  clearTimeout(searchTimer)
  // 300ms debounce, per the spec's guidance for search-as-you-type.
  searchTimer = setTimeout(() => {
    withScrollReset(() => store.setSearchQuery(searchInput.value))
  }, 300)
}

function clearSearch() {
  searchInput.value = ''
  clearTimeout(searchTimer)
  withScrollReset(() => store.setSearchQuery(''))
}
</script>

<template>
  <div class="h-full flex case-interior">
    <SideBar />

    <div class="flex-1 min-w-0 flex flex-col">
      <!-- The cornice: the case's top rail, above the shelves. -->
      <header class="flex-shrink-0 case-cornice px-5 pt-4 pb-3">
        <div class="flex items-start justify-between gap-4">
          <div class="min-w-0">
            <h1 class="text-2xl font-bold leading-tight" style="color: var(--ink)">
              {{ heading }}
              <span
                v-if="store.loaded"
                class="text-base font-normal"
                style="color: var(--ink-soft)"
              >
                {{ store.shelfCount }}
              </span>
            </h1>
            <p class="text-sm mt-0.5" style="color: var(--ink-soft)">{{ subheading }}</p>
          </div>
          <button
            v-if="auth.canEdit"
            class="flex-shrink-0 px-4 py-2 rounded-lg text-sm font-medium transition-colors border"
            style="background: var(--panel-strong); border-color: var(--edge); color: var(--ink)"
            @click="router.push('/search')"
          >
            + Add Book
          </button>
          <span
            v-else
            class="flex-shrink-0 px-3 py-1.5 rounded-lg text-xs border"
            style="border-color: var(--edge); color: var(--ink-soft)"
            title="Shared with you. You can browse but not change it."
          >
            Read-only
          </span>
        </div>

        <div class="mt-3 flex flex-wrap items-center gap-2">
          <div class="relative flex-1 min-w-[180px] max-w-sm">
            <input
              :value="searchInput"
              type="search"
              placeholder="Search title, author or series…"
              class="w-full pl-3 pr-8 py-2 rounded-lg text-sm border focus:outline-none focus:ring-2 focus:ring-amber-300/40 placeholder:text-[var(--ink-soft)]"
              style="background: var(--panel); border-color: var(--edge); color: var(--ink)"
              @input="onSearchInput"
            />
            <button
              v-if="searchInput"
              class="absolute right-2 top-1/2 -translate-y-1/2 text-lg leading-none"
              style="color: var(--ink-soft)"
              aria-label="Clear search"
              @click="clearSearch"
            >
              ×
            </button>
          </div>

          <label class="flex items-center gap-1.5 text-sm" style="color: var(--ink-soft)">
            Sort
            <select
              :value="store.sortKey"
              class="px-2.5 py-2 rounded-lg text-sm border focus:outline-none focus:ring-2 focus:ring-amber-300/40"
              style="background: var(--panel); border-color: var(--edge); color: var(--ink)"
              @change="setSort"
            >
              <option v-for="s in sortOptions" :key="s.value" :value="s.value">
                {{ s.label }}
              </option>
            </select>
          </label>

          <div class="flex rounded-lg p-1" style="background: rgba(0, 0, 0, 0.28)">
            <button
              v-for="mode in ['grid', 'list']"
              :key="mode"
              :class="[
                'px-3 py-1 rounded-md text-sm font-medium capitalize transition-colors',
                store.viewMode === mode ? 'shadow-sm' : '',
              ]"
              :style="{
                background: store.viewMode === mode ? 'var(--panel-strong)' : 'transparent',
                color: 'var(--ink)',
              }"
              @click="store.setViewMode(mode)"
            >
              {{ mode }}
            </button>
          </div>

          <button
            :class="[
              'px-3 py-2 rounded-lg text-sm font-medium border transition-colors',
            ]"
            :style="{
              background: store.groupBySeries ? 'var(--panel-strong)' : 'var(--panel)',
              borderColor: 'var(--edge)',
              color: 'var(--ink)',
            }"
            @click="toggleGrouping"
          >
            {{ store.groupBySeries ? '✓ ' : '' }}Group by series
          </button>

          <button
            v-if="store.counts.needs_review > 0 || store.needsReviewOnly"
            :class="[
              'px-3 py-2 rounded-lg text-sm font-medium border transition-colors',
            ]"
            :style="{
              background: store.needsReviewOnly ? 'rgba(251, 191, 36, 0.3)' : 'var(--panel)',
              borderColor: 'var(--edge)',
              color: 'var(--ink)',
            }"
            @click="toggleNeedsReview"
          >
            {{ store.needsReviewOnly ? '✓ ' : '' }}Needs review
            <span class="ml-1 text-xs">{{ store.counts.needs_review }}</span>
          </button>
        </div>
      </header>

      <main ref="contentRef" class="flex-1 min-h-0 overflow-hidden flex flex-col px-5 py-4">
        <div v-if="store.error" class="text-center py-12">
          <p class="font-medium text-red-300">{{ store.error }}</p>
          <button
            class="mt-4 px-4 py-2 rounded-lg text-sm border"
            style="background: var(--panel-strong); border-color: var(--edge); color: var(--ink)"
            @click="store.fetchBooks()"
          >
            Try again
          </button>
        </div>

        <div
          v-else-if="!store.loaded && store.loading"
          class="text-center py-12"
          style="color: var(--ink-soft)"
        >
          Loading…
        </div>

        <!-- Nothing on this shelf, and nothing anywhere. -->
        <div v-else-if="store.isEmpty && !store.hasAnyBooks" class="text-center py-12">
          <div class="max-w-md mx-auto">
            <h2 class="text-xl font-bold mb-2" style="color: var(--ink)">
              Nothing here yet
            </h2>
            <p v-if="!auth.canEdit" class="mb-6 text-sm" style="color: var(--ink-soft)">
              <template v-if="auth.library">
                {{ auth.library.display_name }} hasn't added any books yet.
              </template>
              <template v-else>
                Nothing has been shared with you yet. Ask someone to share their
                library from their Account page.
              </template>
            </p>
            <p v-else class="mb-6 text-sm" style="color: var(--ink-soft)">
              Search for a book to get started. Screenshots shared to your
              <span class="font-medium">TBR Inbox</span> album in Immich will be added
              here automatically.
            </p>
            <button
              v-if="auth.canEdit"
              class="px-6 py-3 rounded-lg border"
              style="background: var(--panel-strong); border-color: var(--edge); color: var(--ink)"
              @click="router.push('/search')"
            >
              Search for a book
            </button>
          </div>
        </div>

        <!-- This shelf is empty, or the filters exclude everything. -->
        <div v-else-if="store.isEmpty" class="text-center py-12">
          <p style="color: var(--ink-soft)">
            <template v-if="store.searchQuery">No books match that search.</template>
            <template v-else-if="store.shelf === 'library'">
              You have not marked any books as read yet.
            </template>
            <template v-else>Your reading list is empty.</template>
          </p>
          <button
            v-if="store.searchQuery"
            class="mt-3 text-sm underline"
            style="color: var(--ink)"
            @click="clearSearch"
          >
            Clear search
          </button>
        </div>

        <!-- :key on the query shape forces a fresh scroller whenever the result
             set changes identity. RecycleScroller pools and reuses item views,
             and when a list shrinks sharply (275 results down to 3 on a search)
             it can leave recycled nodes from the previous list in the DOM. -->
        <SeriesSections
          v-else-if="store.groupBySeries"
          :key="`series-${viewKey}`"
          :series="store.seriesGroups"
          :standalone="store.standalone"
          @select="openBook"
          @toggle-read="toggleRead"
          @toggle-listened="toggleListened"
          @remove="removeBook"
        />
        <BookGrid
          v-else-if="store.viewMode === 'grid'"
          ref="gridRef"
          :key="`grid-${viewKey}`"
          :books="store.filteredBooks"
          :container-width="contentWidth"
          @select="openBook"
          @toggle-read="toggleRead"
          @toggle-listened="toggleListened"
          @remove="removeBook"
        />
        <BookList
          v-else
          ref="listRef"
          :key="`list-${viewKey}`"
          :books="store.filteredBooks"
          @select="openBook"
          @toggle-read="toggleRead"
          @toggle-listened="toggleListened"
          @remove="removeBook"
        />
      </main>
    </div>

    <BookDialog
      :book-id="openBookId"
      @close="closeBook"
      @changed="store.fetchBooks()"
    />
  </div>
</template>
