<script setup lang="ts">
import { nextTick, onMounted, onBeforeUnmount, ref, shallowRef, watch } from "vue";
import {
  ArrowUp,
  ArrowLeft,
  Check,
  MessageSquare,
  ExternalLink,
  Globe,
  LoaderCircle,
  Maximize2,
  Minimize2,
  RotateCcw,
  Square,
  X,
} from "lucide-vue-next";
import MarkdownReply from "./MarkdownReply.vue";
import ChatMemory from "./ChatMemory.vue";
import MessageTime from "./MessageTime.vue";
import { useChatStream } from "./chatStream";

export type TopicForm = {
  sources: string[];
  max_papers: number;
  exclude: string[];
  fulltext_required: boolean;
  uploads: { id: string; name: string }[];
  selected_upload_ids: string[];
};
export type TopicChanges = Partial<
  Omit<TopicForm, "uploads" | "selected_upload_ids"> & {
    topic: string;
    focus: string;
    year_from: number;
    year_to: number;
    upload_ids: string[];
  }
>;

type Candidate = { title: string; focus: string; rationale?: string; source_ids: number[] };
type Source = { id: number; title: string; url: string; date: string; source?: string };
type Reply = {
  created?: string;
  token?: string;
  question?: string;
  original?: Record<string, unknown>;
  answer: string;
  suggestions: Candidate[];
  sources: Source[];
  query: string;
  search_notice?: string;
  changes?: TopicChanges;
  elapsed_ms?: number;
};
type Turn = Reply & { question: string; created: string; preserved?: string[] };
const props = defineProps<{
  projectId: string;
  saveBeforeSend: () => Promise<void>;
  initialTurns?: Turn[];
  initialDraft?: string;
  initialPending?: string;
  topic: string;
  focus: string;
  yearFrom: number;
  yearTo: number;
  form: TopicForm;
  beginEdit: () => (changes: TopicChanges) => string[] | undefined;
  updated: string[];
  panelOpen: boolean;
  hiddenPanel: boolean;
  busy: boolean;
}>();
const emit = defineEmits<{
  close: [];
  undo: [];
  choose: [value: Candidate];
  settings: [];
  draftChange: [data: { turns: Turn[]; chatDraft: string; pendingQuestion: string }];
}>();

// 只保存本次草稿的完整轮次。中断和失败的请求不作为后续上下文。
const turns = ref<Turn[]>(
  (props.initialTurns || []).map((t) => ({
    ...t,
    sources: t.sources.filter(safeLink),
  })),
);
// 输入框只绑定尚未发送的内容。正在回复的问题另存，刷新后可独立接回。
const pendingQuestion = ref(props.initialPending || "");
const failedQuestion = ref("");
const interrupted = ref<{ question: string; answer: string } | null>(null);
const cancelling = ref(false);
const draft = ref(props.initialDraft || ""),
  error = ref(""),
  expanded = ref(false);
const request = shallowRef<AbortController | null>(null);
const messages = ref<HTMLElement | null>(null);
const started = ref("");
let follow = true;
function trackScroll() {
  const box = messages.value;
  if (box) follow = box.scrollHeight - box.scrollTop - box.clientHeight < 75;
}
function scrollDown() {
  nextTick(() => {
    if (follow && messages.value) messages.value.scrollTop = messages.value.scrollHeight;
  });
}
const { text: partial, phase, consume, reset } = useChatStream(scrollDown);
watch(
  [draft, turns, pendingQuestion],
  () =>
    emit("draftChange", {
      turns: turns.value,
      chatDraft: draft.value,
      pendingQuestion: pendingQuestion.value,
    }),
  {
    flush: "sync",
  },
);
nextTick(scrollDown);
function buildHistory() {
  return turns.value.slice(-4).flatMap((turn) => {
    const options = turn.suggestions.map((s, i) => i + 1 + ". " + s.title + "\n" + s.focus).join("\n");
    const content = [options, turn.answer].filter(Boolean).join("\n");
    return [
      { role: "user", content: turn.question },
      {
        role: "assistant",
        content: Array.from(content).slice(0, 4000).join(""),
      },
    ];
  });
}
function safeLink(source: Source) {
  try {
    const url = new URL(source.url);
    return ["http:", "https:"].includes(url.protocol) && !url.username && !url.password;
  } catch {
    return false;
  }
}
function hostname(source: Source) {
  return new URL(source.url).hostname;
}
function sourceLabel(source: Source) {
  const providers: Record<string, string> = {
    arxiv: "arXiv",
    openalex: "OpenAlex",
    semantic_scholar: "Semantic Scholar",
  };
  return providers[source.source || ""] || "网页 · " + hostname(source);
}
function linkedSources(turn: Turn, candidate: Candidate) {
  return turn.sources.filter((source) => candidate.source_ids.includes(source.id));
}
function choose(candidate: Candidate) {
  expanded.value = false;
  emit("choose", candidate);
}
const compressing = ref(false);
const endpoint = props.projectId
  ? "/api/projects/" + props.projectId + "/discussion"
  : "/api/topics/discuss";
function disconnect() {
  request.value?.abort();
  reset();
  request.value = null;
}
function recover(question: string) {
  pendingQuestion.value = "";
  if (!draft.value) draft.value = question;
  else failedQuestion.value = question;
}
async function cancel() {
  const controller = request.value;
  if (!controller || cancelling.value) return;
  cancelling.value = true;
  controller.abort();
  try {
    if (props.projectId) {
      const r = await fetch(endpoint + "/cancel", { method: "POST" });
      if (!r.ok) throw new Error();
    }
    if (request.value !== controller) return;
    if (!draft.value) draft.value = pendingQuestion.value;
    pendingQuestion.value = "";
  } catch {
    error.value = "未能确认停止状态，请重新打开项目。";
  } finally {
    cancelling.value = false;
    if (request.value === controller) disconnect();
  }
}
defineExpose({ cancel, disconnect });
onBeforeUnmount(disconnect);

watch([() => props.panelOpen, () => props.hiddenPanel, expanded], async () => {
  await nextTick();
  if (messages.value) messages.value.scrollTop = messages.value.scrollHeight;
});
onMounted(() => {
  if (props.projectId && pendingQuestion.value) void respond(true);
});
function send() {
  void respond(false);
}
async function respond(resume: boolean, retry = false) {
  const question = resume ? pendingQuestion.value : retry ? failedQuestion.value : draft.value.trim();
  if (!question || request.value || compressing.value || (!resume && props.busy)) return;
  error.value = "";
  failedQuestion.value = "";
  interrupted.value = null;
  if (!resume) {
    pendingQuestion.value = question;
    if (!retry) draft.value = "";
  }
  const applyChanges = props.beginEdit();
  const latestOptions = [...turns.value].reverse().find((turn) => turn.suggestions.length);
  const controller = new AbortController();
  reset();
  started.value = new Date().toISOString();
  follow = true;
  request.value = controller;
  const body = {
    content: question,
    topic: props.topic.trim(),
    focus: props.focus.trim(),
    year_from: props.yearFrom,
    year_to: props.yearTo,
    form: props.form,
    candidates:
      latestOptions?.suggestions.slice(0, 3).map(({ title, focus }) => ({ title, focus })) ?? [],
    history: props.projectId ? [] : buildHistory(),
  };
  await nextTick();
  if (controller.signal.aborted) return;
  if (messages.value) messages.value.scrollTop = messages.value.scrollHeight;
  try {
    if (!resume) await props.saveBeforeSend();
    if (controller.signal.aborted) return;
    const response = await fetch(
      endpoint,
      resume
        ? { signal: controller.signal }
        : {
            method: "POST",
            headers: {
              "Content-Type": "application/json",
              Accept: "text/event-stream",
            },
            body: JSON.stringify(body),
            signal: controller.signal,
          },
    );
    if (response.status === 204) {
      if (!controller.signal.aborted) {
        recover(question);
        error.value = "上一条消息未完成，可重新发送。";
      }
      return;
    }
    started.value = response.headers.get("X-Reply-Start") || started.value;
    if (!response.ok) {
      const failure = await response.json();
      throw new Error(
        typeof failure.detail === "string" ? failure.detail : "对话请求失败，请检查问题和模型设置。",
      );
    }
    const result: Reply = response.headers.get("content-type")?.includes("text/event-stream")
      ? await consume<Reply>(response, controller.signal)
      : await response.json();
    if (controller.signal.aborted) return;
    if (
      (!result.answer?.trim() && !Object.keys(result.changes ?? {}).length) ||
      !Array.isArray(result.sources) ||
      !Array.isArray(result.suggestions)
    )
      throw new Error("对话服务未返回完整内容，请重试。");
    const answer = result.answer || "已处理调研设置。";
    const changes = { ...result.changes };
    // 断线期间用户可能在另一个窗口修改了字段。只应用仍与发送快照相符的部分。
    if (resume && result.original) {
      const current: Record<string, unknown> = {
        ...body,
        ...body.form,
        year_from: Number.isInteger(body.year_from) ? body.year_from : null,
        year_to: Number.isInteger(body.year_to) ? body.year_to : null,
        upload_ids: body.form.selected_upload_ids,
      };
      for (const field of Object.keys(changes) as (keyof TopicChanges)[]) {
        if (JSON.stringify(result.original[field]) !== JSON.stringify(current[field]))
          delete changes[field];
      }
    }
    const preserved = applyChanges(changes);
    turns.value = [
      ...turns.value,
      {
        question: result.question || question,
        answer,
        token: result.token,
        created: result.created || started.value,
        elapsed_ms: result.elapsed_ms,
        preserved,
        search_notice: result.search_notice,
        query: result.query,
        suggestions: result.suggestions,
        sources: result.sources.filter(safeLink),
      },
    ];
    pendingQuestion.value = "";
    disconnect();
    if (result.suggestions.length && follow) {
      await nextTick();
      const box = messages.value;
      const latest = box?.querySelector(".topic-turn:last-child");
      if (box && latest)
        box.scrollTop += latest.getBoundingClientRect().top - box.getBoundingClientRect().top - 8;
    } else scrollDown();
    await props.saveBeforeSend();
  } catch (e) {
    if (!controller.signal.aborted) {
      if (partial.value) {
        interrupted.value = { question, answer: partial.value };
        failedQuestion.value = question;
        pendingQuestion.value = "";
      } else recover(question);
      error.value =
        e instanceof TypeError || e instanceof SyntaxError
          ? "对话服务暂时不可用，请重试。"
          : (e as Error).message;
    }
  } finally {
    if (request.value === controller && !cancelling.value) {
      request.value = null;
      reset();
    }
  }
}
function keydown(event: KeyboardEvent) {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    send();
  }
}
</script>

<template>
  <aside
    class="chat-pane topic-pane"
    :class="{ 'chat-expanded': expanded }"
    aria-label="研究对话"
    @keydown.esc="expanded = false"
  >
    <header class="chat-header">
      <MessageSquare :size="17" /><b>研究对话</b>
      <ChatMemory
        v-if="projectId && turns.length"
        :task-id="projectId"
        :disabled="!!request || busy"
        :count="turns.length"
        :flush="saveBeforeSend"
        @busy="compressing = $event"
      />
      <button
        class="icon-button expand-chat"
        :aria-label="expanded ? '收起研究对话' : '展开研究对话'"
        @click="expanded = !expanded"
      >
        <Minimize2 v-if="expanded" :size="16" /><Maximize2 v-else :size="16" />
      </button>
      <button class="icon-button close-chat" aria-label="关闭研究对话" @click="emit('close')">
        <X :size="18" />
      </button>
    </header>
    <div
      class="chat-messages"
      ref="messages"
      @scroll="trackScroll"
      role="log"
      aria-label="研究对话"
      aria-live="polite"
    >
      <section v-for="(turn, index) in turns" :key="index" class="topic-turn">
        <article class="chat-message user">
          <p>{{ turn.question }}</p>
          <MessageTime :created="turn.created" />
        </article>
        <article class="chat-message assistant">
          <div class="message-label">
            <span>知序</span><MessageTime :created="turn.created" :elapsed="turn.elapsed_ms" />
          </div>
          <MarkdownReply :content="turn.answer" />
          <p v-if="turn.preserved?.length" class="turn-note">
            已保留你手动修改的{{ turn.preserved.join("、") }}。
          </p>
          <p v-if="turn.search_notice" class="turn-note">
            {{ turn.search_notice }}
          </p>
          <section class="candidate" v-for="(item, i) in turn.suggestions" :key="i">
            <h3><span v-if="i === 0 && turn.suggestions.length > 1">首选</span>{{ item.title }}</h3>
            <p>{{ item.focus }}</p>
            <p v-if="item.rationale" class="rationale">{{ item.rationale }}</p>
            <div class="candidate-actions">
              <details v-if="linkedSources(turn, item).length" class="candidate-sources">
                <summary>相关资料 · {{ linkedSources(turn, item).length }}</summary>
                <a
                  v-for="source in linkedSources(turn, item)"
                  :key="source.id"
                  class="topic-source"
                  :href="source.url"
                  target="_blank"
                  rel="noopener noreferrer"
                  ><span>[{{ source.id }}] {{ source.title }} <ExternalLink :size="12" /></span>
                  <time>{{ sourceLabel(source) }}　{{ source.date?.slice(0, 10) }}</time>
                </a>
              </details>
              <button v-if="topic === item.title && focus === item.focus" class="plain" disabled>
                <Check :size="14" />已填入
              </button>
              <button v-else class="text-button" :disabled="busy" @click="choose(item)">
                <ArrowLeft :size="14" />填入调研
              </button>
            </div>
          </section>
          <details v-if="turn.sources.length" class="chat-sources">
            <summary><Globe :size="14" />全部选题资料 · {{ turn.sources.length }}</summary>
            <p class="search-query" v-if="turn.query">检索词　{{ turn.query }}</p>
            <a
              v-for="source in turn.sources"
              :key="source.id"
              class="topic-source"
              :href="source.url"
              target="_blank"
              rel="noopener noreferrer"
            >
              <span>[{{ source.id }}] {{ source.title || source.url }} <ExternalLink :size="13" /></span>
              <small
                >{{ sourceLabel(source)
                }}<time v-if="source.date"> · {{ source.date.slice(0, 10) }}</time></small
              >
            </a>
          </details>
        </article>
      </section>
      <template v-if="interrupted">
        <article class="chat-message user">
          <p>{{ interrupted.question }}</p>
        </article>
        <article class="chat-message assistant">
          <div class="message-label"><span>知序</span></div>
          <MarkdownReply :content="interrupted.answer" />
        </article>
      </template>
      <template v-if="request">
        <article class="chat-message user">
          <p>{{ pendingQuestion }}</p>
          <MessageTime :created="started" />
        </article>
        <article class="chat-message assistant">
          <div class="message-label"><span>知序</span><MessageTime :created="started" running /></div>
          <MarkdownReply v-if="partial" :content="partial" streaming />
          <div v-else class="chat-thinking"><LoaderCircle :size="16" class="spin" />{{ phase }}…</div>
        </article>
      </template>
    </div>
    <div v-if="error" class="chat-error" role="alert">
      {{ error }}
      <div>
        <button @click="emit('settings')">模型设置</button>
        <button
          v-if="failedQuestion"
          :title="failedQuestion"
          :disabled="busy"
          @click="respond(false, true)"
        >
          <RotateCcw :size="14" />重试上一条
        </button>
        <button v-else :disabled="busy || !draft.trim()" @click="send">
          <RotateCcw :size="14" />重试
        </button>
      </div>
    </div>
    <form class="chat-composer" @submit.prevent="send">
      <textarea
        aria-label="消息"
        v-model="draft"
        maxlength="4000"
        rows="2"
        placeholder="发消息…"
        @keydown="keydown"
        @input="!failedQuestion && (error = '')"
      ></textarea>
      <footer>
        <span v-if="updated.length" role="status" class="draft-status" :title="updated.join('、')">
          <Check :size="14" />已更新{{
            updated.length > 2 ? " " + updated.length + " 项" : updated.join("、")
          }}
        </span>
        <button
          v-if="updated.length"
          class="text-button undo-draft"
          type="button"
          :disabled="busy"
          @click="emit('undo')"
        >
          撤销
        </button>
        <button
          v-if="request"
          class="primary"
          type="button"
          :disabled="cancelling"
          aria-label="停止对话请求"
          title="停止等待"
          @click="cancel"
        >
          <Square :size="15" />
        </button>
        <button
          v-else
          class="primary"
          type="submit"
          :disabled="busy || compressing || !draft.trim()"
          aria-label="发送消息"
          title="Enter 发送，Shift + Enter 换行"
        >
          <ArrowUp :size="18" />
        </button>
      </footer>
    </form>
  </aside>
</template>

<style scoped>
.topic-turn {
  scroll-margin-top: 16px;
}
.candidate {
  border: 1px solid var(--line);
  padding: 14px 14px 8px;
  border-radius: 12px;
  margin: 12px 0;
}
.candidate h3 {
  font-size: 15px;
  font-weight: 600;
  line-height: 1.55;
}
.candidate h3 span {
  color: var(--muted);
  font-weight: 500;
  margin-right: 8px;
  font-size: 12px;
}
.candidate-sources {
  min-width: 0;
  font-size: 13px;
  color: var(--muted);
}
.candidate-sources[open] {
  order: 1;
  flex-basis: 100%;
}
.candidate-sources summary {
  cursor: pointer;
}
.candidate-sources a {
  overflow-wrap: anywhere;
}
.candidate p {
  color: #51545b;
  margin-top: 6px;
  font-size: 14px;
  line-height: 1.7;
}
.candidate .rationale {
  font-size: 13px;
  color: var(--muted);
}
.candidate-actions,
.chat-error > div {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-top: 5px;
}
.candidate-actions a,
.topic-source span {
  color: var(--link);
}
.candidate-actions a:hover,
.topic-source:hover span {
  text-decoration: underline;
}
.candidate-actions button {
  margin-left: auto;
}
.candidate-actions .plain:disabled {
  background: transparent;
}
.topic-source {
  display: flex;
  flex-direction: column;
  padding: 8px 0;
  border-bottom: 1px solid var(--line);
  line-height: 1.6;
}
.topic-source time,
.search-query {
  color: var(--muted);
  font-size: 12px;
}
.topic-source svg {
  vertical-align: middle;
}
.chat-error {
  overflow-wrap: anywhere;
  font-size: 13px;
  max-height: 26dvh;
  overflow: auto;
}
.chat-error > div {
  justify-content: space-between;
}
.chat-error button {
  padding: 0 5px;
}
.draft-status {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  line-height: 1.5;
}
.undo-draft {
  padding: 0 8px;
}
.turn-note {
  color: var(--muted);
  font-size: 13px;
  line-height: 1.6;
  margin-top: 8px;
}
.chat-thinking {
  line-height: 1.8;
  font-size: 13px;
  color: var(--muted);
}
</style>
