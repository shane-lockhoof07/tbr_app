<script setup>
/**
 * One book standing on a shelf: cover, badges and hover actions. Used by the
 * genre shelves and the reading shelf, so they cannot drift apart.
 */
import BookActions from './BookActions.vue'
import BookCover from './BookCover.vue'
import { liftedBookId } from '../utils/shelf'
import { badge } from '../utils/library'
import { displayTitle } from '../utils/title'
import { useLibraryStore } from '../stores/library'

const library = useLibraryStore()

defineProps({
  book: { type: Object, required: true },
  width: { type: Number, required: true },
  height: { type: Number, required: true },
  // Position along the shelf, for the left-to-right arrival.
  index: { type: Number, default: 0 },
})

const emit = defineEmits(['select', 'action'])

// Shelves carry no captions, so the title and author are a hover away.
function label(book) {
  const by = book.authors?.length ? ` by ${book.authors.join(', ')}` : ''
  return `${displayTitle(book)}${by}`
}
</script>

<template>
  <div
    :style="{ '--i': index, width: `${width}px` }"
    class="shelf-book book-arrive group flex-shrink-0 cursor-pointer rounded focus:outline-none focus-visible:ring-2 focus-visible:ring-amber-200"
    role="button"
    tabindex="0"
    :aria-label="`Open ${label(book)}`"
    :title="label(book)"
    @click="emit('select', book.id)"
    @keydown.enter.self="emit('select', book.id)"
    @keydown.space.prevent.self="emit('select', book.id)"
  >
    <div class="relative transition-transform duration-200 group-hover:-translate-y-1.5">
      <div
        class="book-cover book-standing"
        :class="{ 'is-lifted': liftedBookId === book.id }"
        :data-cover-id="book.id"
        :style="{ width: `${width}px`, height: `${height}px` }"
      >
        <BookCover :book="book" />

        <!-- Format markers, so finished books are identifiable at a glance
             without opening them. -->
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
          v-if="badge(library.books[book.id], book)"
          class="library-badge absolute bottom-1.5 right-1.5 z-[3] text-[10px] font-bold px-1.5 py-0.5 rounded shadow"
          :title="badge(library.books[book.id], book).title"
        >
          {{ badge(library.books[book.id], book).short }}
        </span>

        <span
          v-if="book.needs_review"
          class="absolute top-1.5 z-[3] bg-amber-400 text-amber-950 text-[10px] font-bold px-1.5 py-0.5 rounded shadow"
          :class="book.reading_since ? 'right-7' : 'right-1.5'"
          title="Added automatically — worth a check"
        >
          NEW
        </span>

        <!-- The backdrop keeps pointer-events none at all times so a click on
             the dimmed area falls through to the book and opens the dialog;
             only the buttons inside re-enable them. -->
        <div
          class="absolute inset-0 z-[4] flex items-center justify-center bg-black/70 opacity-0 pointer-events-none transition-opacity duration-150 group-hover:opacity-100 group-focus-within:opacity-100"
        >
          <BookActions
            :book="book"
            variant="overlay"
            @action="(name, value) => emit('action', book, name, value)"
          />
        </div>
      </div>

      <!-- Outside the cover, which clips: the ribbon pokes out of the top. -->
      <span
        v-if="book.reading_since && liftedBookId !== book.id"
        class="reading-ribbon"
        aria-hidden="true"
      ></span>
    </div>
  </div>
</template>
