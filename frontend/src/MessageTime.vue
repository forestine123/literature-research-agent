<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from "vue";
import { duration, messageTime } from "./time";
const props = defineProps<{ created: string; running?: boolean; elapsed?: number }>();
const now = ref(Date.now());
let handle: ReturnType<typeof setInterval> | undefined;
watch(
  () => props.running,
  (active) => {
    clearInterval(handle);
    if (active) handle = setInterval(() => (now.value = Date.now()), 1000);
  },
  { immediate: true },
);
onUnmounted(() => clearInterval(handle));
const date = computed(() => new Date(props.created));
const label = computed(() => messageTime(date.value));
const elapsed = computed(() =>
  props.running ? Math.max(0, now.value - date.value.getTime()) : props.elapsed,
);
</script>

<template>
  <time v-if="label" :datetime="created" :title="date.toLocaleString('zh-CN', { hour12: false })"
    >{{ label }}<template v-if="elapsed != null"> · {{ duration(elapsed) }}</template></time
  >
</template>
