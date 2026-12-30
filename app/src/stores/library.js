import { defineStore } from 'pinia'
import { ref } from 'vue'

import api from '../services/api'
import { askConfirm } from '../utils/confirm'
import { formatBytes } from '../utils/library'
import { sendFiles } from '../utils/upload'

/** Downloaded and downloadable books. Off (and silent) where the server has no library. */
export const useLibraryStore = defineStore('library', () => {
  const enabled = ref(false)
  const kbps = ref(128)
  // Book id -> { ebook, audiobook }: 'have', 'coming', 'free', 'maybe' or null.
  const books = ref({})
  // Finished books whose download is still there: keep or remove?
  const askKeep = ref([])
  // Item ids of the files this device is sending. Here, not in the open book,
  // so closing the book doesn't stop them.
  const sending = ref(new Set())

  async function refresh() {
    try {
      const data = await api.library()
      enabled.value = data.enabled
      kbps.value = data.kbps ?? 128
      books.value = data.books
      askKeep.value = data.ask_keep
    } catch {
      // The shelves work without it; the panel in a book says what is wrong.
    }
  }

  async function keep(bookId) {
    await api.keepDownload(bookId)
    await refresh()
  }

  // The browser asks before the page is closed or reloaded.
  const warn = (event) => event.preventDefault()

  /**
   * Send files somebody owns. Resolves once they are on their way, with a
   * promise for the end of it.
   */
  async function sendOwn(bookId, kind, files) {
    const state = await api.startUpload(bookId, kind, files)
    const id = state.item_id
    if (sending.value.has(id)) return { finished: Promise.resolve() }
    sending.value.add(id)
    window.addEventListener('beforeunload', warn)
    const finished = sendFiles(files, state, api.sendPiece, { stopped: () => !sending.value.has(id) }).finally(() => {
      sending.value.delete(id)
      if (!sending.value.size) window.removeEventListener('beforeunload', warn)
    })
    return { finished }
  }

  /** Ask, then delete the files. False if they changed their mind. */
  async function remove(items, title) {
    const size = formatBytes(items.reduce((n, i) => n + (i.size_bytes || 0), 0))
    // Not finished yet, so there is nothing to lose.
    const sure = items.every((i) => i.status === 'uploading' || i.status === 'failed') || await askConfirm({
      title: items.some((i) => i.own) ? `Remove your copy of “${title}”?` : `Remove the download of “${title}”?`,
      detail:
        (items.some((i) => i.own) ? 'It can’t be downloaded again from here, so keep the original file. ' : '') +
        `This ${size ? `frees ${size}` : 'deletes the files'} and takes it out of the reading apps for everyone. ` +
        'The book, your rating and your notes stay on your shelf.',
      action: 'Remove',
    })
    if (!sure) return false
    for (const item of items) {
      sending.value.delete(item.id)
      try {
        await api.removeDownload(item.id)
      } catch (e) {
        if (e.status === 404) continue // somebody else just removed it
        if (e.status !== 409) throw e
        const anyway = await askConfirm({
          title: `${e.message}.`,
          detail: 'If you remove it, they lose their copy too.',
          action: 'Remove anyway',
        })
        if (!anyway) {
          await refresh()
          return false
        }
        await api.removeDownload(item.id, { anyway: true })
      }
    }
    await refresh()
    return true
  }

  function reset() {
    enabled.value = false
    books.value = {}
    askKeep.value = []
    sending.value.clear()
  }

  return { enabled, kbps, books, askKeep, sending, refresh, keep, sendOwn, remove, reset }
})
