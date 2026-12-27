<script setup lang="ts">
import { onMounted, onUnmounted, ref } from "vue";
import { PencilLine, Trash2 } from "lucide-vue-next";
import type { Project } from "./useProjects";

const props = defineProps<{
  trigger: HTMLButtonElement;
  item: Project;
  busy: boolean;
  running: boolean;
}>();
const emit = defineEmits<{ dismiss: []; edit: [item: Project]; remove: [item: Project] }>();
const panel = ref<HTMLElement>();

function position() {
  const el = panel.value;
  if (!el) return;
  const anchor = props.trigger.getBoundingClientRect();
  if (!anchor.width || !props.trigger.isConnected) return emit("dismiss");
  const gap = 5;
  const margin = 8;
  const right = document.documentElement.clientWidth - el.offsetWidth - margin;
  const bottom = window.innerHeight - el.offsetHeight - margin;
  const below = anchor.bottom + gap;
  const above = anchor.top - el.offsetHeight - gap;
  el.style.left = Math.max(margin, Math.min(anchor.left - 4, right)) + "px";
  el.style.top = Math.max(margin, below <= bottom ? below : above) + "px";
  el.style.transformOrigin = below <= bottom ? "top left" : "bottom left";
}

function dismissOutside(event: Event) {
  const target = event.target as Node;
  if (!panel.value?.contains(target) && !props.trigger.contains(target)) emit("dismiss");
}
function close() {
  props.trigger.focus({ preventScroll: true });
  emit("dismiss");
}
function move(step: number) {
  const items = Array.from(panel.value!.querySelectorAll<HTMLButtonElement>("button:enabled"));
  const i = items.findIndex((node) => node === document.activeElement);
  items[(i + step + items.length) % items.length]?.focus({ preventScroll: true });
}
onMounted(() => {
  position();
  move(1);
  window.addEventListener("resize", position);
  document.addEventListener("pointerdown", dismissOutside, true);
  document.addEventListener("focusin", dismissOutside, true);
});
onUnmounted(() => {
  window.removeEventListener("resize", position);
  document.removeEventListener("pointerdown", dismissOutside, true);
  document.removeEventListener("focusin", dismissOutside, true);
});
</script>

<template>
  <Teleport to="body">
    <div
      id="project-menu"
      ref="panel"
      class="project-menu"
      role="menu"
      aria-label="项目操作"
      @keydown.esc.stop.prevent="close"
      @keydown.tab="close"
      @keydown.down.prevent="move(1)"
      @keydown.up.prevent="move(-1)"
    >
      <button role="menuitem" tabindex="-1" :disabled="busy" @click="emit('edit', item)">
        <PencilLine :size="17" />重命名
      </button>
      <div role="separator"></div>
      <button
        class="remove"
        role="menuitem"
        tabindex="-1"
        :disabled="busy || running"
        :title="running ? '请先停止调研' : undefined"
        @click="emit('remove', item)"
      >
        <Trash2 :size="17" />移入回收站
      </button>
    </div>
  </Teleport>
</template>

<style scoped>
.project-menu {
  position: fixed;
  z-index: 100;
  width: min(158px, calc(100vw - 16px));
  max-height: calc(100dvh - 16px);
  overflow: auto;
  padding: 5px;
  border: 1px solid #18191e12;
  border-radius: 14px;
  background: white;
  box-shadow: 0 4px 12px #17192308, 0 12px 34px #17192316;
}
.project-menu button {
  width: 100%;
  justify-content: flex-start;
  gap: 11px;
  min-height: 40px;
  padding: 0 12px;
  border-radius: 9px;
  font-size: 14px;
  color: var(--ink);
}
.project-menu button:enabled:is(:hover, :focus-visible) {
  background: #f2f3f5;
  outline: none;
}
.project-menu .remove {
  color: #cf3535;
}
.project-menu .remove:enabled:is(:hover, :focus-visible) {
  background: #fff1f0;
}
.project-menu button:disabled {
  color: #92949c;
  background: none;
}
.project-menu [role="separator"] {
  height: 1px;
  margin: 4px 9px;
  background: var(--line);
}
@media (pointer: coarse) {
  .project-menu button { min-height: 44px; }
}
@media (prefers-reduced-motion: no-preference) {
  .project-menu { animation: reveal 120ms ease-out; }
  @keyframes reveal {
    from { opacity: 0; transform: scale(0.97); }
  }
}
</style>
