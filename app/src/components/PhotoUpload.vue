<script setup>
/**
 * Add books from photos: a cover, a shelf, or a screenshot of a list.
 *
 * Each photo is read by the server's vision model and its books go straight
 * onto To Be Read; unsure ones are flagged for review like any other. The list
 * below shows every photo being read, including those sent from another device.
 */
import { computed, ref } from 'vue'

import api from '../services/api'
import { useLivePhotos } from '../stores/photos'
import { photoSummary } from '../utils/photos'

const MAX_MB = 20

// A camera button is only worth showing on something you would hold up to a book.
const hasCamera = window.matchMedia('(pointer: coarse)').matches

const camera = ref(null)
const picker = ref(null)
const dragging = ref(false)
const store = useLivePhotos()
// Photos the server doesn't have yet, or wouldn't take.
const sending = ref([])
const stillSending = computed(() => sending.value.some((p) => p.status === 'queued' || p.status === 'sending'))
const photos = computed(() => [...sending.value, ...store.photos])

const queue = []
let busy = false
let nextId = 0

function add(files) {
  for (const file of files) {
    sending.value.unshift({ id: nextId++, name: file.name || 'Photo', status: 'queued' })
    // The entry as the list holds it, so changing it updates the page.
    queue.push([file, sending.value[0]])
  }
  send()
}

// One at a time, so a phone on a slow connection finishes some of them rather
// than half of each. Once sent, a photo is on the server's list instead.
async function send() {
  if (busy) return
  busy = true
  while (queue.length) {
    const [file, photo] = queue.shift()
    if (file.size > MAX_MB * 1024 * 1024) {
      Object.assign(photo, { status: 'failed', error: `Too large: ${MAX_MB} MB at most.` })
      continue
    }
    photo.status = 'sending'
    try {
      const result = await api.uploadPhoto(file)
      if (result.status === 'duplicate') {
        Object.assign(photo, { status: 'duplicate', books: result.books })
      } else {
        await store.refresh()
        sending.value = sending.value.filter((p) => p !== photo)
      }
    } catch (e) {
      // The connection dropped, or a proxy gave up waiting, but the server may
      // well have the photo.
      const lost = e.status === 0 || e.status === 504 || e.status === 524
      Object.assign(photo, {
        status: 'failed',
        error: lost
          ? 'Lost the connection. If the photo arrived, it will show up in this list.'
          : e.message,
      })
    }
  }
  busy = false
}

function sentAt(photo) {
  const time = new Date(photo.added_at).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })
  return photo.source === 'immich' ? `From Immich, ${time}` : `Sent ${time}`
}

function picked(event) {
  add([...event.target.files])
  event.target.value = '' // so the same photo can be chosen again
}

function dropped(event) {
  dragging.value = false
  add([...event.dataTransfer.files])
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

    <p v-if="store.unfinished" class="mt-4 text-sm" style="color: var(--ink-soft)">
      {{ store.unfinished }} {{ store.unfinished === 1 ? 'photo' : 'photos' }} still to be read.
      <template v-if="!stillSending">You can leave this page, or follow along on another device.</template>
    </p>
    <ul v-if="photos.length" class="mt-3 space-y-2" aria-live="polite">
      <li
        v-for="photo in photos"
        :key="photo.asset_id ?? photo.id"
        class="flex items-start gap-3 rounded-lg border px-4 py-3 text-sm"
        style="background: var(--panel); border-color: var(--edge)"
      >
        <!-- The server keeps no file names; the picture says which one it is. -->
        <img
          v-if="photo.asset_id"
          :src="api.assetThumbnailUrl(photo.asset_id, 'thumbnail')"
          alt=""
          loading="lazy"
          class="w-12 h-16 flex-shrink-0 rounded object-cover"
          style="background: var(--panel-strong)"
        />
        <div class="min-w-0 flex-1">
          <p class="font-medium truncate" style="color: var(--ink)">{{ photo.name ?? sentAt(photo) }}</p>
          <p :class="{ 'text-red-300': photo.status === 'failed' }" :style="photo.status === 'failed' ? undefined : { color: 'var(--ink-soft)' }">
            {{ photoSummary(photo) }}
          </p>
          <ul v-if="photo.books?.length" class="mt-1.5 space-y-0.5" style="color: var(--ink)">
            <li v-for="book in photo.books" :key="book.id">
              {{ book.title }}<span v-if="book.authors?.length" style="color: var(--ink-soft)"> by {{ book.authors.join(', ') }}</span>
              <span v-if="book.needs_review" class="ml-1.5 px-2 py-0.5 rounded-full text-[11px] font-medium bg-amber-300/25 text-amber-100">Needs review</span>
            </li>
          </ul>
        </div>
      </li>
    </ul>
  </section>
</template>
