import { computed, onUnmounted, ref, watch } from "vue";
type StageEvent = { kind: string; stage: string; message: string; at: string };
export function stageTimes(events: StageEvent[], status: string, now: number) {
  const byStage: Record<string, number> = {};
  let stage = "",
    start = 0,
    last = 0;
  const end = (at: number) => {
    if (stage) byStage[stage] = (byStage[stage] || 0) + Math.max(0, at - start);
    stage = "";
  };
  for (const e of events) {
    const at = Date.parse(e.at);
    if (!Number.isFinite(at)) continue;
    if (e.kind === "stage") {
      end(last);
      stage = e.stage;
      start = at;
    } else if (e.kind === "interrupted") end(last);
    else if (
      ["supplement", "paused", "cancelled", "failed", "completed"].includes(e.kind) ||
      (e.kind === "checkpoint" && e.message === "阶段完成")
    )
      end(at);
    last = at;
  }
  end(["running", "cancelling"].includes(status) ? now : last);
  return {
    byStage,
    total: Object.keys(byStage).length ? Object.values(byStage).reduce((a, b) => a + b, 0) : null,
  };
}
export function useStageTimes(props: { task: { status: string }; events: StageEvent[] }) {
  const clock = ref(Date.now());
  let timer: ReturnType<typeof setInterval>;
  watch(
    () => props.task.status,
    (status) => {
      clearInterval(timer);
      if (["running", "cancelling"].includes(status))
        timer = setInterval(() => (clock.value = Date.now()), 1000);
    },
    { immediate: true },
  );
  onUnmounted(() => clearInterval(timer));
  return computed(() => stageTimes(props.events, props.task.status, clock.value));
}

export function duration(ms: number) {
  if (!Number.isFinite(ms) || ms < 0) return "—";
  if (ms < 1000) return ms === 0 ? "0 秒" : "<1 秒";
  const n = Math.floor(ms / 1000),
    m = Math.floor(n / 60),
    s = n % 60;
  return m >= 60
    ? Math.floor(m / 60) + " 小时 " + (m % 60) + " 分"
    : m
      ? m + " 分 " + s + " 秒"
      : s + " 秒";
}
export function messageTime(d: Date) {
  if (!Number.isFinite(d.getTime())) return "";
  const now = new Date();
  const clock = d.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
  if (d.toDateString() === now.toDateString()) return clock;
  const yesterday = new Date(now);
  yesterday.setDate(now.getDate() - 1);
  if (d.toDateString() === yesterday.toDateString()) return "昨天 " + clock;
  return (
    (d.getFullYear() === now.getFullYear() ? "" : d.getFullYear() + "/") +
    (d.getMonth() + 1) +
    "/" +
    d.getDate() +
    " " +
    clock
  );
}
