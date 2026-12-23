<script setup>
/**
 * Add books from photos: a cover, a shelf, or a screenshot of a list.
 *
 * Each photo is read by the server's vision model and its books go straight
 * onto To Be Read; unsure ones are flagged for review like any other.
 */
import { ref } from 'vue'

import api from '../services/api'

const MAX_MB = 20

// A camera button is only worth showing on something you would hold up to a book.
const hasCamera = window.matchMedia('(pointer: coarse)').matches

const camera = ref(null)
const picker = ref(null)
const dragging = ref(false)
const photos = ref([])

const queue = []
let sending = false
let nextId = 0

function add(files) {
  for (const file of files) {
    photos.value.unshift({ id: nextId++, name: file.name || 'Photo', state: 'queued' })
    // The entry as the list holds it, so changing it updates the page.
    queue.push([file, photos.value[0]])
  }
  send()
}

// One at a time: each photo is a model call, and a spending limit should stop
// the next one rather than race it.
async function send() {
  if (sending) return
  sending = true
  while (queue.length) {
    const [file, photo] = queue.shift()
    if (file.size > MAX_MB * 1024 * 1024) {
      Object.assign(photo, { state: 'error', message: `Too large: ${MAX_MB} MB at most.` })
      continue
    }
    photo.state = 'reading'
    try {
      const result = await api.uploadPhoto(file)
      Object.assign(photo, { state: result.status, books: result.books, owned: result.already_owned })
    } catch (e) {
      // The connection dropped, or a proxy gave up waiting, but the server may
      // well have the photo and still be reading it.
      const lost = e.status === 0 || e.status === 504 || e.status === 524
      Object.assign(photo, {
        state: 'error',
        message: lost
          ? 'Lost the connection. If the photo arrived, its books will still appear on your shelf.'
          : e.message,
      })
    }
  }
  sending = false
}

function picked(event) {
  add([...event.target.files])
  event.target.value = '' // so the same photo can be chosen again
}

function dropped(event) {
  dragging.value = false
  add([...event.dataTransfer.files])
}

function summary(photo) {
  if (photo.state === 'queued') return 'Waiting its turn…'
  if (photo.state === 'reading') return 'Reading… this can take a minute.'
  if (photo.state === 'waiting') {
    return 'Saved. The local AI is busy, so its books will be added when it’s free.'
  }
  if (photo.state === 'duplicate') return 'You’ve added this photo before. Its books:'
  if (photo.state === 'error') return photo.message
  const owned = photo.owned
    ? `${photo.owned} ${photo.owned === 1 ? 'book was' : 'books were'} already in your library.`
    : ''
  if (photo.books.length) return `Added to To Be Read. ${owned}`
  return owned || 'No books found in this photo.'
}
</script>

<template>
  <section aria-label="Add from a photo">
    <div
      class="rounded-lg border-2 border-dashed px-4 py-6 text-center transition-colors"
      :style="{
        borderColor: dragging ? '#f0d797' : 'var(--edge)',
        background: dragging ? 'var(--panel-strong)' : 'var(--panel)',
      }"
      @dragover.prevent="dragging = true"
      @dragleave.prevent="dragging = false"
      @drop.prevent="dropped"
    >
      <h2 class="font-display text-xl font-medium" style="color: var(--ink)">Add from a photo</h2>
      <p class="mt-1 text-sm" style="color: var(--ink-soft)">
        A cover, a shelf, or a screenshot of a list. Every book in it goes on To Be Read.
      </p>

      <div class="mt-4 flex flex-wrap justify-center gap-2">
        <button
          v-if="hasCamera"
          type="button"
          class="brass-button px-4 py-2 rounded-lg text-sm font-semibold border"
          @click="camera.click()"
        >
          Take a photo
        </button>
        <button
          type="button"
          class="px-4 py-2 rounded-lg text-sm font-semibold border"
          :class="{ 'brass-button': !hasCamera }"
          :style="hasCamera ? { borderColor: 'var(--edge)', color: 'var(--ink)' } : undefined"
          @click="picker.click()"
        >
          Choose photos
        </button>
      </div>
      <input ref="camera" type="file" accept="image/*" capture="environment" hidden @change="picked" />
      <input ref="picker" type="file" accept="image/*,.heic,.heif" multiple hidden @change="picked" />

      <p class="mt-3 text-xs" style="color: var(--ink-soft)">
        <template v-if="!hasCamera">Or drop them here. </template>JPEG, PNG, WebP or HEIC, up to {{ MAX_MB }} MB each.
      </p>
    </div>

    <ul v-if="photos.length" class="mt-3 space-y-2" aria-live="polite">
      <li
        v-for="photo in photos"
        :key="photo.id"
        class="rounded-lg border px-4 py-3 text-sm"
        style="background: var(--panel); border-color: var(--edge)"
      >
        <p class="font-medium truncate" style="color: var(--ink)">{{ photo.name }}</p>
        <p :class="{ 'text-red-300': photo.state === 'error' }" :style="photo.state === 'error' ? undefined : { color: 'var(--ink-soft)' }">
          {{ summary(photo) }}
        </p>
        <ul v-if="photo.books?.length" class="mt-1.5 space-y-0.5" style="color: var(--ink)">
          <li v-for="book in photo.books" :key="book.id">
            {{ book.title }}<span v-if="book.authors?.length" style="color: var(--ink-soft)"> by {{ book.authors.join(', ') }}</span>
            <span v-if="book.needs_review" class="ml-1.5 px-2 py-0.5 rounded-full text-[11px] font-medium bg-amber-300/25 text-amber-100">Needs review</span>
          </li>
        </ul>
      </li>
    </ul>
  </section>
</template>
