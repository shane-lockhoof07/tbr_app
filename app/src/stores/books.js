import { defineStore } from 'pinia'
import { computed, ref, watch } from 'vue'

import api from '../services/api'
import { useAuthStore } from './auth'

const PREFS_KEY = 'tbr_prefs'

// View preferences persist locally (replacing @capacitor/preferences); the books
// themselves live on the server.
function loadPrefs() {
  try {
    return JSON.parse(localStorage.getItem(PREFS_KEY)) || {}
  } catch {
    return {}
  }
}

function savePrefs(prefs) {
  try {
    localStorage.setItem(PREFS_KEY, JSON.stringify(prefs))
  } catch {
    // Private browsing and blocked site data both throw here. Preferences are a
    // convenience, so losing them is not worth surfacing to the user.
  }
}

export const useBooksStore = defineStore('books', () => {
  const prefs = loadPrefs()
  const auth = useAuthStore()

  // State
  const books = ref([])
  const seriesGroups = ref([])
  const standalone = ref([])
  const counts = ref({ unread: 0, read: 0, needs_review: 0, total: 0 })

  // 'tbr' = want to read, 'library' = already read. The app is organized around
  // these two shelves rather than a generic filter: the sidebar switches between
  // them, and each maps to the API's is_read filter at request time.
  const shelf = ref(prefs.shelf ?? 'tbr')
  const sortKey = ref(prefs.sortKey ?? 'date_added_desc')
  const viewMode = ref(prefs.viewMode ?? 'grid')
  const groupBySeries = ref(prefs.groupBySeries ?? false)
  // Collapsed by default on narrow screens: an expanded 14rem rail leaves too
  // little room for the shelves on a phone. A stored preference still wins.
  const sidebarOpen = ref(
    prefs.sidebarOpen ??
      (typeof window === 'undefined' ? true : window.innerWidth >= 768)
  )
  const needsReviewOnly = ref(false)
  const searchQuery = ref('')

  const loading = ref(false)
  const error = ref(null)
  // Distinguishes "no books yet" from "not loaded yet" so the empty state does
  // not flash before the first response arrives.
  const loaded = ref(false)

  // The server owns filtering and sorting, so this is just what it returned.
  const filteredBooks = computed(() => books.value)
  const isEmpty = computed(() => loaded.value && books.value.length === 0)
  const hasAnyBooks = computed(() => counts.value.total > 0)
  const shelfCount = computed(() =>
    shelf.value === 'library' ? counts.value.read : counts.value.unread
  )

  watch([shelf, sortKey, viewMode, groupBySeries, sidebarOpen], () => {
    savePrefs({
      shelf: shelf.value,
      sortKey: sortKey.value,
      viewMode: viewMode.value,
      groupBySeries: groupBySeries.value,
      sidebarOpen: sidebarOpen.value,
    })
  })

  // Guards against out-of-order responses. Typing in the search box fires a
  // request per debounce tick, and a slower earlier one can land after a faster
  // later one — which would leave the list showing results for a query the user
  // has already moved past.
  let requestId = 0

  /** Fetch the current view from the server. */
  async function fetchBooks() {
    const thisRequest = ++requestId
    loading.value = true
    error.value = null
    try {
      const data = await api.listBooks({
        filter: shelf.value === 'library' ? 'read' : 'unread',
        sort: sortKey.value,
        groupBySeries: groupBySeries.value,
        needsReview: needsReviewOnly.value ? true : undefined,
        q: searchQuery.value.trim() || undefined,
        owner: auth.libraryId || undefined,
      })

      if (thisRequest !== requestId) return

      counts.value = data.counts

      if (groupBySeries.value) {
        seriesGroups.value = data.series
        standalone.value = data.standalone
        // Keep a flat list too, so grid/list rendering and lookups work the
        // same regardless of grouping.
        books.value = [...data.series.flatMap((s) => s.books), ...data.standalone]
      } else {
        seriesGroups.value = []
        standalone.value = []
        books.value = data.books
      }
      loaded.value = true
    } catch (e) {
      if (thisRequest !== requestId) return
      error.value = e.message
      books.value = []
      seriesGroups.value = []
      standalone.value = []
    } finally {
      // Only the newest request controls the spinner, or a stale response
      // would clear it while a newer fetch is still in flight.
      if (thisRequest === requestId) loading.value = false
    }
  }

  // Mutations write to the server first, then reconcile local state with the
  // response. The previous implementation only mutated the in-memory array, so
  // every change was lost on reload.

  async function addBook(book) {
    const created = await api.createBook(book)
    await fetchBooks()
    return created
  }

  async function updateBook(id, updates) {
    const updated = await api.updateBook(id, updates)
    patchLocal(id, updated)
    // Marking a book read moves it between shelves, so the current view and the
    // badge counts both change. Notes and other in-place edits do not.
    if ('is_read' in updates || 'needs_review' in updates) {
      await fetchBooks()
    }
    return updated
  }

  async function deleteBook(id) {
    await api.deleteBook(id)
    books.value = books.value.filter((b) => b.id !== id)
    for (const group of seriesGroups.value) {
      group.books = group.books.filter((b) => b.id !== id)
    }
    standalone.value = standalone.value.filter((b) => b.id !== id)
    await fetchBooks()
  }

  async function markReviewed(id) {
    const updated = await api.markReviewed(id)
    patchLocal(id, updated)
    await fetchBooks()
    return updated
  }

  /** Merge a server response into whichever local lists hold that book. */
  function patchLocal(id, updated) {
    const apply = (list) => {
      const i = list.findIndex((b) => b.id === id)
      if (i !== -1) list[i] = { ...list[i], ...updated }
    }
    apply(books.value)
    apply(standalone.value)
    for (const group of seriesGroups.value) apply(group.books)
  }

  // Setters refetch, since the server decides what the new view contains.
  function setShelf(value) {
    if (shelf.value === value) return
    shelf.value = value
    return fetchBooks()
  }

  function toggleSidebar() {
    sidebarOpen.value = !sidebarOpen.value
  }

  function setSortKey(value) {
    if (sortKey.value === value) return
    sortKey.value = value
    return fetchBooks()
  }

  function setViewMode(value) {
    // Purely presentational — no refetch.
    viewMode.value = value
  }

  function toggleGroupBySeries() {
    groupBySeries.value = !groupBySeries.value
    return fetchBooks()
  }

  function setNeedsReviewOnly(value) {
    if (needsReviewOnly.value === value) return
    needsReviewOnly.value = value
    return fetchBooks()
  }

  function setSearchQuery(value) {
    searchQuery.value = value
    return fetchBooks()
  }

  /** Forget everything shown, e.g. on sign-out or switching library. */
  function reset() {
    requestId++
    books.value = []
    seriesGroups.value = []
    standalone.value = []
    counts.value = { unread: 0, read: 0, needs_review: 0, total: 0 }
    loaded.value = false
    error.value = null
    needsReviewOnly.value = false
    searchQuery.value = ''
  }

  return {
    // State
    books,
    seriesGroups,
    standalone,
    counts,
    shelf,
    sidebarOpen,
    sortKey,
    viewMode,
    groupBySeries,
    needsReviewOnly,
    searchQuery,
    loading,
    error,
    loaded,
    // Computed
    filteredBooks,
    isEmpty,
    hasAnyBooks,
    shelfCount,
    // Actions
    fetchBooks,
    addBook,
    updateBook,
    deleteBook,
    markReviewed,
    setShelf,
    toggleSidebar,
    setSortKey,
    setViewMode,
    toggleGroupBySeries,
    setNeedsReviewOnly,
    setSearchQuery,
    reset,
  }
})
