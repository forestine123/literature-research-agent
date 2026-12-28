<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from "vue";
import { Activity, CheckCircle2, WifiOff, ArrowUpRight, PauseCircle } from "lucide-vue-next";
import { duration, stageTimes } from "./time";
const props = defineProps<{ task: any; events: any[]; connection: string; showDetails: boolean }>();
defineEmits(["details"]);
const now = ref(Date.now());
let clock: ReturnType<typeof setInterval>;
onMounted(() => {
  clock = setInterval(() => (now.value = Date.now()), 1000);
});
onUnmounted(() => clearInterval(clock));
const elapsed = computed(() => stageTimes(props.events, props.task.status, now.value).total);
const names: Record<string, string> = {
  search: "检索文献",
  read: "阅读与提取",
  analyse: "比较与分析",
  outline: "整理大纲",
  write: "写作与核验",
};
const active = computed(() => ["running", "queued", "cancelling"].includes(props.task.status));
const done = computed(() => props.task.state?.done?.length || 0);
const latest = computed(() => props.events[props.events.length - 1]);
const age = computed(() =>
  Math.max(
    0,
    Math.floor((now.value - new Date(latest.value?.at || props.task.updated).getTime()) / 1000),
  ),
);
const heading = computed(
  () =>
    ({
      completed: "调研成果已就绪",
      failed: "任务暂停，需要处理",
      interrupted: "服务中断，进度已保留",
      paused: "调研已暂停",
      cancelled: "调研已取消",
      cancelling: "正在停止，等待当前步骤结束",
      queued: "任务已排队，准备开始",
    })[props.task.status as string] || `正在${names[props.task.stage] || "调研"}`,
);
const detail = computed(() => {
  if (props.task.status === "completed") return "可以阅读报告、回查原文，或在右侧继续聊这个课题。";
  if (props.task.status === "paused") return props.task.error || "已保存进度，继续时会从最近的检查点开始。";
  if (props.task.status === "cancelled") return "已完成的材料仍可查看。";
  if (!active.value) return props.task.error || "可以从已有检查点继续，详细记录保留在执行链路中。";
  if (props.connection === "reconnecting")
    return "进度连接暂时中断，正在重连并查询任务状态；不代表任务已停止。";
  if (age.value > 60) return "当前步骤还没有返回新进展。模型推理或文献下载可能需要一些时间。";
  return latest.value?.message || "正在准备检索计划，进展会显示在这里。";
});
</script>

<template>
  <section :class="['run-status', task.status]" aria-label="任务运行状态" role="status">
    <div class="run-status-icon">
      <CheckCircle2 v-if="task.status === 'completed'" :size="20" /><WifiOff
        v-else-if="connection === 'reconnecting'"
        :size="20"
      /><Activity v-else-if="active" :size="20" /><PauseCircle v-else :size="20" />
    </div>
    <div class="run-status-copy">
      <strong>{{ heading }}</strong>
      <p>{{ detail }}</p>
      <div v-if="active" class="run-status-meta">
        <span v-if="elapsed !== null">已用 {{ duration(elapsed) }}</span
        ><span>阶段完成 {{ done }} / 5</span
        ><span>{{
          connection === "reconnecting"
            ? "正在重新连接"
            : connection === "connecting"
              ? "正在连接进度"
              : "进度已连接"
        }}</span
        ><span>{{ age < 5 ? "刚刚更新" : `${age} 秒前更新` }}</span>
      </div>
    </div>
    <button v-if="showDetails" class="plain run-details" @click="$emit('details')">
      查看过程<ArrowUpRight :size="15" />
    </button>
  </section>
</template>
