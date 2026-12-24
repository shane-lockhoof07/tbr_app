<script setup>
// Preferences are loaded by the books store from localStorage on creation.
import { onMounted, ref } from 'vue'

import ConfirmDialog from './components/ConfirmDialog.vue'
import api from './services/api'

const demo = ref(false)
onMounted(async () => {
  try {
    demo.value = (await api.demoInfo()).enabled
  } catch {
    demo.value = false
  }
})
</script>

<template>
  <!-- h-full, not min-h-screen: the height chain from html down to the scroller
       has to be bounded for virtualization to work. See src/style.css. -->
  <div class="h-full case-interior flex flex-col">
    <div
      v-if="demo"
      class="flex-shrink-0 text-center text-xs py-1.5 px-3"
      style="background: rgba(180, 120, 20, 0.85); color: #1c1208"
      role="status"
    >
      Demo · all data is made up and resets nightly · AI answers are canned, at no cost
    </div>
    <div class="flex-1 min-h-0">
      <router-view />
    </div>
    <ConfirmDialog />
  </div>
</template>
