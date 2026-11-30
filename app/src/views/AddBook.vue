<script setup>
import { useRouter } from 'vue-router'

const router = useRouter()

const goBack = () => {
  router.push('/')
}
</script>

<template>
  <div class="h-full overflow-y-auto case-interior">
    <div class="max-w-3xl mx-auto px-4 py-8">
      <!-- Header -->
      <div class="mb-6">
        <button @click="goBack" class="hover:underline flex items-center gap-1" style="color: var(--ink-soft)">
          ← Back
        </button>
      </div>

      <!-- Add Options -->
      <div class="rounded-lg shadow-sm border border-[color:var(--edge)] bg-[color:var(--panel)] p-6">
        <h1 class="text-2xl font-bold mb-6" style="color: var(--ink)">Add a Book</h1>

        <div class="space-y-4">
          <button
            @click="router.push('/search')"
            class="w-full border-2 hover:bg-white/10 rounded-lg p-6 transition-all text-left group"
          >
            <div class="flex items-center gap-4">
              <div class="text-4xl">🔍</div>
              <div>
                <h3 class="text-lg font-semibold" style="color: var(--ink)">Search by Title or Author</h3>
                <p class="text-sm" style="color: var(--ink-soft)">Find books using Google Books</p>
              </div>
            </div>
          </button>

          <button
            class="w-full border-2 hover:bg-white/10 rounded-lg p-6 transition-all text-left group"
            disabled
          >
            <div class="flex items-center gap-4">
              <div class="text-4xl">📸</div>
              <div>
                <h3 class="text-lg font-semibold" style="color: var(--ink)">Take a Photo</h3>
                <p class="text-sm" style="color: var(--ink-soft)">Capture a book cover or screenshot (Coming soon)</p>
              </div>
            </div>
          </button>

          <button
            class="w-full border-2 hover:bg-white/10 rounded-lg p-6 transition-all text-left group"
            disabled
          >
            <div class="flex items-center gap-4">
              <div class="text-4xl">🖼️</div>
              <div>
                <h3 class="text-lg font-semibold" style="color: var(--ink)">Choose from Photos</h3>
                <p class="text-sm" style="color: var(--ink-soft)">Select an image from your library (Coming soon)</p>
              </div>
            </div>
          </button>
        </div>
      </div>
    </div>
  </div>
</template>
