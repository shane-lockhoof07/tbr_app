<script setup>
import BookActions from './BookActions.vue'
import { liftedBookId } from '../utils/shelf'
import { displayTitle } from '../utils/title'
import BookCover from './BookCover.vue'

defineProps({
  book: { type: Object, required: true },
})

const emit = defineEmits(['select', 'toggle-read', 'toggle-listened', 'remove'])
</script>

<template>
  <div
    class="shelf-card group text-left w-full flex flex-col justify-end cursor-pointer focus:outline-none focus-visible:ring-2 focus-visible:ring-amber-300/60 rounded"
    role="button"
    tabindex="0"
    :aria-label="`Open ${displayTitle(book)}`"
    @click="emit('select', book.id)"
    @keydown.enter.self="emit('select', book.id)"
    @keydown.space.prevent.self="emit('select', book.id)"
  >
    <!-- Metadata above the book, the way a shelf label reads before you look
         down at the spines. Placeholders keep rows aligned across a grid where
         not every book has all three. -->
    <div class="mb-1.5 mx-auto w-[78%] space-y-0.5">
      <h3
        class="text-[13px] font-semibold leading-tight line-clamp-2"
        style="color: var(--ink)"
      >
        {{ displayTitle(book) }}
      </h3>
      <p class="text-[11px] leading-tight truncate" style="color: var(--ink-soft)">
        {{ book.authors?.length ? book.authors.join(', ') : '—' }}
      </p>
      <p class="text-[11px] leading-tight truncate" style="color: var(--ink-soft)">
        {{ book.genre || '—' }}
      </p>
      <p class="text-[11px] leading-tight truncate italic" style="color: var(--ink-soft)">
        <template v-if="book.series_name">
          {{ book.series_name
          }}<template v-if="book.series_position"> #{{ book.series_position }}</template>
        </template>
        <template v-else>&nbsp;</template>
      </p>
    </div>

    <!-- The .book-cover class draws the spine, page block and shadow;
         .shelf-plank puts the board directly beneath the book. Lifting on
         hover reads as pulling the book off the shelf. -->
    <div class="shelf-plank">
      <div
        class="book-cover book-standing aspect-[2/3] transition-transform duration-200 group-hover:-translate-y-1.5"
        :class="{ 'is-lifted': liftedBookId === book.id }"
        :data-cover-id="book.id"
      >
        <BookCover :book="book" />
        <span
              v-if="book.rating !== null && book.rating !== undefined"
              class="absolute top-1.5 left-1.5 z-[3] bg-amber-400/90 text-amber-950 text-[10px] font-bold px-1.5 py-0.5 rounded shadow"
              :title="`Rated ${book.rating} out of 10`"
            >
              ★ {{ book.rating }}
            </span>

            <div class="absolute bottom-1.5 left-1.5 z-[3] flex gap-1">
          <span
            v-if="book.is_read"
            class="bg-green-500/85 text-[10px] px-1.5 py-0.5 rounded shadow"
            title="Read"
          >
            📖
          </span>
          <span
            v-if="book.is_listened"
            class="bg-indigo-400/85 text-[10px] px-1.5 py-0.5 rounded shadow"
            title="Listened"
          >
            🎧
          </span>
        </div>

        <span
          v-if="book.needs_review"
          class="absolute top-1.5 right-1.5 z-[3] bg-amber-400 text-amber-950 text-[10px] font-bold px-1.5 py-0.5 rounded shadow"
          title="Added automatically — worth a check"
        >
          NEW
        </span>

        <!-- Centred over the cover. The backdrop keeps pointer-events none
             at all times so a click on the dimmed area falls through to the
             card and opens the dialog; only the buttons re-enable them. -->
        <div
          class="absolute inset-0 z-[4] flex items-center justify-center bg-black/70 opacity-0 pointer-events-none transition-opacity duration-150 group-hover:opacity-100 group-focus-within:opacity-100"
        >
          <BookActions
            :book="book"
            variant="overlay"
            @toggle-read="emit('toggle-read', book)"
            @toggle-listened="emit('toggle-listened', book)"
            @remove="emit('remove', book)"
          />
        </div>
      </div>
    </div>
  </div>
</template>
