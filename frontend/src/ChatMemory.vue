<script setup lang="ts">
import { onMounted, onBeforeUnmount, ref, watch } from "vue";
import { FoldVertical, LoaderCircle } from "lucide-vue-next";
const props = defineProps<{
  taskId: string;
  count: number;
  disabled: boolean;
  flush?: () => Promise<void>;
}>();
const emit = defineEmits<{ busy: [value: boolean] }>();
const panel = ref<HTMLElement>();
const open = ref(false),
  busy = ref(false),
  error = ref("");
const data = ref<{ summary: string; covered: number; total: number }>();
async function load(compress = false) {
  if (busy.value) return;
  const id = props.taskId;
  busy.value = true;
  if (compress) emit("busy", true);
  error.value = "";
  try {
    await props.flush?.();
    const r = await fetch("/api/context/" + id + (compress ? "/compress" : ""), {
      method: compress ? "POST" : "GET",
    });
    const result = await r.json();
    if (!r.ok) throw new Error(typeof result.detail === "string" ? result.detail : "上下文读取失败");
    if (props.taskId === id) data.value = result;
  } catch (e) {
    error.value = e instanceof TypeError ? "连接中断，请重试" : (e as Error).message;
  } finally {
    busy.value = false;
    if (compress) emit("busy", false);
  }
}
function toggle() {
  open.value = !open.value;
  if (open.value) void load();
}
function outside(event: Event) {
  if (!panel.value?.contains(event.target as Node)) open.value = false;
}
watch(
  () => [props.count, props.disabled],
  () => {
    if (open.value && !props.disabled) void load();
  },
);
onMounted(() => document.addEventListener("pointerdown", outside));
onBeforeUnmount(() => document.removeEventListener("pointerdown", outside));
</script>
<template>
  <div ref="panel" class="chat-memory" @keydown.esc.stop="open = false">
    <button
      class="icon-button"
      :aria-expanded="open"
      aria-label="会话上下文"
      title="查看或压缩上下文"
      @click="toggle"
    >
      <LoaderCircle v-if="busy" class="spin" :size="16" /><FoldVertical v-else :size="17" />
    </button>
    <section v-if="open" class="memory-popover" aria-label="上下文摘要">
      <div class="memory-row">
        <strong>会话上下文</strong><small v-if="data">共 {{ data.total }} 轮</small>
      </div>
      <p v-if="data?.summary">{{ data.summary }}</p>
      <div v-if="error" role="alert">{{ error }}</div>
      <div class="memory-row">
        <small>{{ data?.covered ? "已压缩前 " + data.covered + " 轮" : "压缩后保留原对话" }}</small>
        <button
          class="plain"
          :disabled="busy || disabled || !data || data.total <= data.covered"
          @click="load(true)"
        >
          {{ busy ? "处理中…" : "压缩上下文" }}
        </button>
      </div>
    </section>
  </div>
</template>
<style scoped>
.chat-memory {
  position: relative;
}
.memory-popover {
  position: absolute;
  right: -45px;
  top: calc(100% + 7px);
  width: min(300px, calc(100vw - 54px));
  border: 1px solid var(--line);
  background: white;
  box-shadow: 0 6px 26px #10182814;
  z-index: 12;
  border-radius: 12px;
  padding: 14px;
  line-height: 1.7;
  font-size: 13px;
}
.memory-popover p {
  max-height: min(32vh, 285px);
  overflow: auto;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  margin: 10px 0;
}
.memory-popover [role="alert"] {
  color: var(--danger);
  margin-top: 8px;
}
.memory-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}
.memory-row:last-child {
  margin-top: 12px;
}
.memory-row small {
  color: #667085;
  font-size: 12px;
}
.memory-row button {
  font-size: 13px;
  padding: 4px 8px;
  border: 1px solid var(--line);
  border-radius: 7px;
}
</style>
