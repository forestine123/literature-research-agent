<script setup lang="ts">
import { computed, ref } from "vue";
import { Check, ChevronDown, LoaderCircle, ArrowUpRight, Circle, AlertCircle } from "lucide-vue-next";
import { evidenceLabel } from "./readingContext";
import { duration, useStageTimes } from "./time";
const props = defineProps<{ task: any; events: any[] }>();
const emit = defineEmits(["navigate"]);
const times = useStageTimes(props);
const expanded = ref("");
const state = computed(() => props.task.state || {});
const round = computed(() => (state.value.round || 0) + (state.value.next_queries?.length ? 1 : 0));
const stages = [
  { id: "search", name: "规划与检索", tool: "检索规划 · 学术搜索 · 去重", target: "papers" },
  { id: "read", name: "阅读与提取", tool: "相关性筛选 · PDF 解析 · 证据提取", target: "evidence" },
  { id: "analyse", name: "多文献分析", tool: "子主题分析 · 跨文献综合", target: "comparison" },
  { id: "outline", name: "组织大纲", tool: "章节规划 · 引用绑定", target: "report" },
  { id: "write", name: "写作与审查", tool: "证据写作 · 支持性审查 · 导出", target: "report" },
];
function status(id: string) {
  if (state.value.done?.includes(id)) return "completed";
  if (props.task.stage === id)
    return ["running", "queued"].includes(props.task.status) ? "running" : props.task.status;
  return props.task.status === "cancelled" ? "skipped" : "pending";
}
const labels: Record<string, string> = {
  completed: "已完成",
  running: "执行中",
  pending: "等待执行",
  skipped: "未执行",
  failed: "失败",
  interrupted: "已中断",
  paused: "已暂停",
  cancelled: "已取消",
  cancelling: "正在停止",
};
function output(id: string) {
  const s = state.value;
  if (status(id) === "pending") return "";
  const count = (n: number | undefined, unit: string) => n ? n + " " + unit : "";
  const join = (...items: string[]) => items.filter(Boolean).join(" · ");
  switch (id) {
    case "search":
      return join(
        props.task.request.include_online === false ? "" :
          round.value > 1 ? count(round.value, "批检索") : count(s.plan?.queries?.length, "条检索词"),
        count(s.papers?.length, "篇文献"),
      );
    case "read":
      return join(
        count(Object.values(s.readings || {}).filter((r: any) => r.level === "fulltext").length, "篇全文"),
        count(s.evidence?.length, "条证据"),
      );
    case "analyse":
      return s.analysis?.claims?.length
        ? join(count(s.plan?.subtopics?.length, "个子主题"), count(s.analysis.claims.length, "条综合结论"))
        : s.audited_papers?.length ? `已复核 ${s.audited_papers.length} 篇文献` : "";
    case "outline": return count(s.outline?.sections?.length, "个章节");
    case "write": return count(s.sections?.length, "节正文");
    default: return "";
  }
}
function showResult(stage: typeof stages[number]) {
  if (stage.id === "outline" || stage.id === "analyse") {
    expanded.value = expanded.value === stage.id ? "" : stage.id;
    return;
  }
  emit("navigate", stage.target);
}
function calls(id: string) {
  const all = props.events.filter((e) => e.stage === id);
  const map = new Map<string, any>();
  for (const e of all.filter((e) => e.kind === "tool")) map.set(e.detail.call_id, e);
  return [...map.values()].map((e) =>
    e.detail.status === "running" && !["running", "queued", "cancelling"].includes(props.task.status)
      ? {
          ...e,
          detail: { ...e.detail, status: "interrupted" },
          message: "调用没有完成记录，任务已结束或中断。",
        }
      : e,
  );
}
function notes(id: string) {
  return props.events.filter(
    (e) =>
      e.stage === id &&
      [
        "source",
        "relevance",
        "review",
        "retry",
        "fallback",
        "supplement",
        "search_batch",
        "audit_batch",
        "evidence_audit",
        "failed",
        "paused",
        "checkpoint",
      ].includes(e.kind),
  );
}
function toolResult(detail: any) {
  const value = detail.output;
  if (!value) return "等待工具返回结果";
  if (value.candidates != null) return `返回 ${value.candidates} 条候选记录，按条件去重筛选后进入文献库`;
  if (value.level)
    return `${({ fulltext: "全文可读", abstract: "仅摘要", unavailable: "未获得可读材料" } as Record<string, string>)[value.level] || value.level} · ${value.pages} 页 · ${value.blocks} 个文本块`;
  if (value.indexed_blocks != null) return `已索引 ${value.indexed_blocks} 个文本块，可用于定位原文`;
  if (value.hits != null) return `命中 ${value.hits} 个相关片段，供后续证据提取`;
  return value.error_type ? `调用未完成：${value.error_type}` : "结果已保存";
}
function input(id: string) {
  const s = state.value;
  return (
    {
      search: props.task.request.focus || props.task.topic,
      read: `文献 ${s.papers?.length || 0} 篇 · 未纳入 ${s.skipped_papers?.length || 0} 篇`,
      analyse: (s.plan?.dimensions || []).join(" / "),
      outline: "依据综合分析及有效证据组织章节",
      write: "按章节证据写作，审查后保存 Markdown 与 JSON",
    } as Record<string, string>
  )[id];
}
</script>
<template>
  <section class="execution-trace" aria-label="执行链路">
    <header class="trace-heading">
      <div><h3>执行过程</h3></div>
      <span
        ><template v-if="times.total !== null">累计 {{ duration(times.total) }} · </template
        >{{ state.done?.length || 0 }} / 5 阶段</span
      >
    </header>

    <p v-if="state.reused_from" class="trace-reused">
      本版复用已保存的检索、阅读、分析与大纲，只重新写作与审查；用量含原版本累计。<a
        :href="'#task/' + state.reused_from"
        >查看原版真实工具调用 →</a
      >
    </p>
    <article v-for="(stage, i) in stages" :key="stage.id" :class="['trace-stage', status(stage.id)]">
      <button
        class="trace-toggle"
        :aria-expanded="expanded === stage.id"
        :aria-controls="'trace-' + stage.id"
        @click="expanded = expanded === stage.id ? '' : stage.id"
      >
        <span class="trace-node"
          ><Check v-if="status(stage.id) === 'completed'" :size="18" /><LoaderCircle
            v-else-if="status(stage.id) === 'running'"
            class="spin"
            :size="18" /><AlertCircle
            v-else-if="['failed', 'interrupted'].includes(status(stage.id))"
            :size="18" /><Circle v-else :size="16"
        /></span>
        <span class="trace-label"
          ><strong>0{{ i + 1 }} · {{ stage.name }}</strong></span
        ><span class="trace-state"
          ><template v-if="stage.id in times.byStage"
            >{{ duration(times.byStage[stage.id]) }} · </template
          >{{ labels[status(stage.id)] || status(stage.id) }}</span
        ><ChevronDown :size="16" :class="{ rotated: expanded === stage.id }" />
      </button>
      <div class="trace-outcome" v-if="output(stage.id)">
        <span>{{ output(stage.id) }}</span
        ><button
          v-if="state.done?.includes(stage.id) || (stage.id === 'read' && state.evidence?.length)"
          @click="showResult(stage)"
        >
          <template v-if="['analyse', 'outline'].includes(stage.id)">{{ expanded === stage.id ? "收起" : "展开成果" }}</template>
          <template v-else>查看成果<ArrowUpRight :size="14" /></template>
        </button>
      </div>
      <Transition name="panel"
        ><div v-if="expanded === stage.id" :id="'trace-' + stage.id" class="trace-body">
          <div v-if="stage.id === 'outline' && state.outline" class="trace-outline">
            <p v-for="(section, j) in state.outline.sections" :key="j">
              {{ Number(j) + 1 }}. {{ section.title }}
              <small>· {{ section.evidence_ids.length }} 条证据</small>
            </p>
          </div>
          <div v-if="stage.id === 'analyse' && state.analysis" class="trace-analysis">
            <b>综合结论</b>
            <p v-for="(claim, j) in state.analysis.claims" :key="j">
              {{ claim.text
              }}<button
                v-for="id in claim.evidence_ids"
                :key="id"
                @click="emit('navigate', { target: 'evidence', evidenceId: id })"
              >
                {{ evidenceLabel(state.evidence, id) }}
              </button>
            </p>
          </div>
          <div class="trace-input">
            <b>本阶段输入</b>
            <p>{{ input(stage.id) }}</p>
            <ul v-if="stage.id === 'search' && state.plan">
              <li v-for="query in state.plan.queries" :key="query">{{ query }}</li>
            </ul>
          </div>
          <div v-if="state.usage?.[stage.id]" class="trace-meter">
            模型调用 {{ state.usage[stage.id].calls }} 次 ·
            {{
              (state.usage[stage.id].input_tokens + state.usage[stage.id].output_tokens).toLocaleString()
            }}
            tokens
          </div>
          <div v-for="call in calls(stage.id)" :key="call.detail.call_id" class="tool-call">
            <header>
              <b>{{ call.detail.tool }}</b
              ><span
                >{{ labels[call.detail.status] || call.detail.status
                }}<template v-if="call.detail.elapsed_ms != null">
                  · {{ (call.detail.elapsed_ms / 1000).toFixed(1) }}s</template
                ></span
              >
            </header>
            <p>{{ toolResult(call.detail) }}</p>
            <p v-if="call.detail.input?.title" class="tool-subject">{{ call.detail.input.title }}</p>
            <details>
              <summary>输入与输出摘要</summary>
              <pre>{{
                JSON.stringify({ input: call.detail.input, output: call.detail.output }, null, 2)
              }}</pre>
            </details>
            <button
              v-if="call.detail.input?.paper_id"
              class="tool-artifact"
              @click="emit('navigate', { target: 'papers', paperId: call.detail.input.paper_id })"
            >
              查看对应论文与阅读结果<ArrowUpRight :size="14" />
            </button>
          </div>
          <div v-for="event in notes(stage.id)" :key="event.id" class="trace-note">
            <time :datetime="event.at" :title="new Date(event.at).toLocaleString('zh-CN')">{{
              new Date(event.at).toLocaleTimeString("zh-CN")
            }}</time
            ><span>{{ event.message }}</span>
            <details v-if="Object.keys(event.detail || {}).length">
              <summary>详情</summary>
              <pre>{{ JSON.stringify(event.detail, null, 2) }}</pre>
            </details>
          </div>
        </div></Transition
      >
    </article>
  </section>
</template>

<style scoped>
.execution-trace .trace-stage {
  border: 0;
  border-bottom: 1px solid var(--line);
  border-radius: 0;
}
.execution-trace .trace-toggle {
  padding: 16px 0 8px;
}
.execution-trace .trace-outcome {
  margin-left: 44px;
  margin-right: 0;
  font-size: 13px;
}
.execution-trace
  :is(.trace-outcome button, .tool-artifact, .trace-body summary, .trace-analysis button) {
  color: var(--accent);
}
.execution-trace :is(.trace-label strong, .trace-heading h3) {
  color: var(--ink);
}
.execution-trace :is(.trace-state, .trace-meter, .trace-help, .trace-body summary) {
  font-size: 13px;
}
.execution-trace .tool-call {
  background: var(--wash);
  border-color: var(--line);
}

.tool-subject {
  color: var(--muted);
  font-size: 12px;
}
.trace-reused {
  padding: 12px;
  border: 1px solid var(--border);
  background: var(--wash);
  color: var(--muted);
  border-radius: 8px;
  font-size: 12px;
  line-height: 1.8;
}
.trace-reused a {
  color: var(--link);
  text-decoration: underline;
  display: block;
}
.tool-artifact {
  color: var(--link);
  min-height: 36px;
  margin-top: 6px;
}
.trace-analysis {
  font-size: 13px;
  line-height: 1.9;
  margin-top: 16px;
}
.trace-analysis button {
  display: inline-flex;
  color: var(--link);
  font-size: 11px;
  padding: 4px 6px;
  border: 1px solid var(--border);
  border-radius: 5px;
  margin: 3px;
}
.trace-analysis small {
  color: var(--muted);
}
.trace-body details {
  margin: 6px 0 0;
  border: 0;
  padding: 0;
}
.trace-body summary {
  margin: 0;
}
.trace-note details {
  display: block;
}
.execution-trace {
  margin-bottom: 24px;
}
.trace-heading {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
}
.trace-eyebrow {
  font-size: 10px;
  letter-spacing: 1.7px;
  color: #6980b0;
}
.trace-heading h3 {
  font-size: 18px;
  margin: 8px 0;
  color: var(--ink);
}
.trace-heading > span {
  white-space: nowrap;
  font-size: 12px;
  color: var(--muted);
}
.trace-help {
  font-size: 12px;
  color: var(--muted);
  line-height: 1.8;
}
.trace-stage {
  border: 1px solid var(--line);
  border-radius: 12px;
  margin-top: 12px;
  background: #fff;
  position: relative;
}
.execution-trace .trace-toggle:not(:has(+ .trace-outcome)) {
  padding-bottom: 16px;
}
.trace-toggle {
  width: 100%;
  text-align: left;
  justify-content: flex-start;
  padding: 16px;
  gap: 12px;
}
.trace-node {
  width: 32px;
  height: 32px;
  border-radius: 50%;
  display: grid;
  place-items: center;
  color: #7a879b;
  background: #f1f4f9;
  flex-shrink: 0;
}
.completed .trace-node {
  background: var(--soft);
  color: var(--ink);
}
.running .trace-node {
  background: var(--selected);
  color: var(--link);
}
.failed .trace-node {
  color: #b64f4f;
  background: #fff0ee;
}
.trace-label {
  flex: 1;
  min-width: 0;
}
.trace-label strong {
  display: block;
  font-size: 14px;
  color: var(--ink);
}
.trace-label small {
  display: block;
  margin-top: 6px;
  color: var(--muted);
  font-size: 12px;
}
.trace-state {
  font-size: 11px;
  white-space: nowrap;
  color: var(--muted);
}
.trace-toggle > svg {
  transition: transform 220ms ease;
}
.rotated {
  transform: rotate(180deg);
}
.trace-outcome {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  align-items: center;
  margin: 0 16px 14px 60px;
  font-size: 12px;
  color: var(--muted);
}
.trace-outcome button {
  color: var(--link);
  min-height: 32px;
  white-space: nowrap;
}
.trace-body {
  padding: 0 18px 18px;
  border-top: 1px solid var(--line);
}
.trace-input {
  padding-top: 14px;
  font-size: 12px;
  color: var(--muted);
}
.trace-input p,
.trace-input li {
  line-height: 1.8;
}
.trace-meter {
  font-size: 11px;
  color: var(--muted);
  padding: 10px 0;
}
.tool-call {
  border: 1px solid var(--line);
  border-radius: 8px;
  padding: 12px;
  margin-top: 8px;
  background: var(--wash);
  font-size: 12px;
}
.tool-call header {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}
.tool-call header span {
  color: var(--muted);
}
.tool-call p {
  line-height: 1.8;
}
.trace-body summary {
  cursor: pointer;
  color: var(--link);
  font-size: 12px;
  padding: 5px 0;
}
.trace-body pre {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  max-height: 250px;
  overflow: auto;
  font-size: 12px;
  background: var(--wash);
  padding: 12px;
  border-radius: 6px;
}
.trace-note {
  padding: 10px 0;
  border-bottom: 1px solid #edf0f5;
  font-size: 12px;
  line-height: 1.8;
}
.trace-note time {
  color: #7b89a0;
  margin-right: 10px;
}
.trace-outline {
  font-size: 13px;
  line-height: 1.8;
}
.trace-outline small {
  color: var(--muted);
}
@media (max-width: 780px) {
  .trace-toggle {
    padding: 12px;
    gap: 8px;
  }
  .trace-outcome {
    margin-left: 16px;
    flex-wrap: wrap;
  }
  .trace-label small {
    font-size: 11px;
  }
  .trace-heading h3 {
    font-size: 16px;
  }
  .trace-state {
    font-size: 10px;
  }
}
</style>
