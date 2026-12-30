import { defineStore } from 'pinia'
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'

import api from '../services/api'
import { anyFinished, isUnfinished } from '../utils/photos'
import { useAuthStore } from './auth'

const BUSY_MS = 4000
// Slow, but not never: a photo may be sent from another device.
const IDLE_MS = 30000

/**
 * Photos the server is reading, whichever device sent them.
 *
 * The server keeps the list, so a phone can send photos and be put away while
 * a computer shows how they are getting on.
 */
export const usePhotosStore = defineStore('photos', () => {
  const auth = useAuthStore()

  const photos = ref([])
  const unfinished = computed(() => photos.value.filter(isUnfinished).length)
  // Goes up when a photo has been read, which is when there may be new books.
  const finishedCount = ref(0)

  let watchers = 0
  let timer = null
  let requestId = 0
  let looked = false

  async function refresh() {
    clearTimeout(timer)
    if (!auth.canOwnBooks) return
    const mine = ++requestId
    try {
      const after = (await api.listPhotos()).photos
      if (mine !== requestId) return
      if (anyFinished(looked ? photos.value : null, after)) finishedCount.value++
      photos.value = after
      looked = true
    } catch {
      // Keep what was last known; the next look may do better.
    }
    if (mine === requestId) schedule()
  }

  function schedule() {
    clearTimeout(timer)
    if (!watchers || document.hidden) return
    timer = setTimeout(refresh, unfinished.value ? BUSY_MS : IDLE_MS)
  }

  function onVisibility() {
    if (document.hidden) clearTimeout(timer)
    else refresh()
  }

  function start() {
    if (watchers++ === 0) document.addEventListener('visibilitychange', onVisibility)
    refresh()
  }

  function stop() {
    if (--watchers > 0) return
    document.removeEventListener('visibilitychange', onVisibility)
    clearTimeout(timer)
  }

  // The next person to sign in on this device must not see the last one's.
  watch(
    () => auth.user?.id,
    () => {
      requestId++
      photos.value = []
      looked = false
    }
  )

  return { photos, unfinished, finishedCount, refresh, start, stop }
})

/** Keep the list fresh for as long as the calling component is on the page. */
export function useLivePhotos() {
  const store = usePhotosStore()
  onMounted(store.start)
  onUnmounted(store.stop)
  return store
}
