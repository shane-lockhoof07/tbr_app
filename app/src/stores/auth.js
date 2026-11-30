import { defineStore } from 'pinia'
import { computed, ref } from 'vue'

import api, { setUnauthorizedHandler } from '../services/api'

const LIBRARY_KEY = 'tbr_library'

function readLibrary() {
  try {
    return localStorage.getItem(LIBRARY_KEY)
  } catch {
    return null
  }
}

function writeLibrary(id) {
  try {
    if (id) localStorage.setItem(LIBRARY_KEY, id)
    else localStorage.removeItem(LIBRARY_KEY)
  } catch {
    // Remembering the last library is a convenience; losing it is harmless.
  }
}

/**
 * Who is signed in, and which library they are looking at.
 *
 * Everything here is advisory: the server decides what each request may do.
 * The UI uses it to avoid offering actions that would only fail.
 */
export const useAuthStore = defineStore('auth', () => {
  const user = ref(null)
  // True once we have asked the server whether anyone is signed in.
  const checked = ref(false)
  const libraryId = ref(readLibrary())

  const libraries = computed(() => user.value?.libraries ?? [])
  const isAdmin = computed(() => user.value?.role === 'admin')
  const canOwnBooks = computed(() => ['admin', 'member'].includes(user.value?.role))
  const library = computed(
    () => libraries.value.find((l) => l.owner_id === libraryId.value) ?? libraries.value[0] ?? null
  )
  const canEdit = computed(() => Boolean(library.value?.can_edit))
  const isOwnLibrary = computed(() => library.value?.owner_id === user.value?.id)

  function settleLibrary() {
    // Fall back to the first library if the remembered one is gone (a share
    // was revoked, or a different person signed in on this device).
    const id = library.value?.owner_id ?? null
    libraryId.value = id
    writeLibrary(id)
  }

  async function load() {
    try {
      user.value = await api.me()
    } catch {
      user.value = null
    }
    checked.value = true
    settleLibrary()
  }

  async function login(username, password) {
    await api.login(username, password)
    await load()
  }

  function forget() {
    user.value = null
    libraryId.value = null
    writeLibrary(null)
    // The service worker keeps the last library response for offline use.
    // On a shared device the next person must not find it there.
    try {
      globalThis.caches?.delete('library')
    } catch {
      // No Cache Storage (private mode, old browser): nothing was cached.
    }
  }

  async function logout() {
    try {
      await api.logout()
    } finally {
      forget()
    }
  }

  function setLibrary(id) {
    libraryId.value = id
    settleLibrary()
  }

  return {
    user,
    checked,
    libraryId,
    libraries,
    library,
    isAdmin,
    canOwnBooks,
    canEdit,
    isOwnLibrary,
    load,
    login,
    logout,
    forget,
    setLibrary,
  }
})

/** Wire a 401 anywhere to "go to the login screen". Called once at startup. */
export function installUnauthorizedHandler(router) {
  setUnauthorizedHandler(() => {
    const auth = useAuthStore()
    if (!auth.user) return
    auth.forget()
    const here = router.currentRoute.value
    if (here.name !== 'Login') {
      router.push({ name: 'Login', query: { next: here.fullPath, expired: '1' } })
    }
  })
}
