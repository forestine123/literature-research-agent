<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from "vue";
import {
  MessageSquare,
  ArrowUp,
  LoaderCircle,
  Quote,
  Copy,
  Square,
  ArrowDown,
  Maximize2,
  Minimize2,
  BookOpen,
  X,
  ArrowUpRight,
  Pin,
} from "lucide-vue-next";
import type { Scope } from "./readingContext";
import MarkdownReply from "./MarkdownReply.vue";
import ChatMemory from "./ChatMemory.vue";
import MessageTime from "./MessageTime.vue";
import { useChatStream } from "./chatStream";

type Source = {
  id: string;
  title: string;
  page: number | null;
  level: string;
  quote: string;
  kind: string;
};
type Message = {
  id: number;
  task_id: string;
  created: string;
  content: string;
  status: string;
  role: string;
  evidence_ids: string[];
  context?: {
    suggestions?: { title: string; focus: string }[];
    web_sources?: { url: string; title: string }[];
    elapsed_ms?: number;
    sources?: Source[];
    scope?: Scope;
    target?: Scope;
    mode?: string;
    partial?: boolean;
  };
};
const props = defineProps<{
  sessionId: string;
  panelOpen: boolean;
  hiddenPanel: boolean;
  taskId: string;
  view: Scope;
  selectedText: string;
}>();
const emit = defineEmits(["cite", "clearSelection", "locate", "open", "close", "activity"]);
const messages = ref<Message[]>([]);
const failedMessage = ref("");
const draftKey = "litresearch-composer:" + props.taskId;
const draft = ref(localStorage.getItem(draftKey) || ""),
  error = ref(""),
  sending = ref(false);
watch(
  draft,
  (value) => {
    if (value) localStorage.setItem(draftKey, value);
    else localStorage.removeItem(draftKey);
  },
  { flush: "sync" },
);
const list = ref<HTMLElement | null>(null),
  input = ref<HTMLTextAreaElement | null>(null);
const expanded = ref(false),
  away = ref(false),
  copied = ref<number | null>(null);
const online = ref(true),
  cancelling = ref(false),
  otherBusy = ref(false);
const scope = ref<Scope | null>(null);
function safeWebUrl(link: string) {
  try {
    const url = new URL(link);
    if (["http:", "https:"].includes(url.protocol) && !url.username && !url.password) return url.href;
  } catch {}
  return undefined;
}
const compressing = ref(false);
const working = computed(() => sending.value || messages.value.some((m) => m.status === "running"));
const {
  text: partial,
  phase,
  consume,
  reset,
} = useChatStream(() => {
  nextTick(() => {
    if (!away.value) bottom(true);
  });
});
let responseStream: AbortController | undefined;
let streamingId = 0;
async function followMessage(id: number) {
  if (responseStream || disposed) return;
  const controller = new AbortController();
  if (streamingId !== id) reset();
  streamingId = id;
  responseStream = controller;
  let completed = false;
  try {
    const r = await fetch(endpoint + "/messages/" + id + "/stream?task_id=" + props.taskId, {
      signal: controller.signal,
    });
    if (r.status === 204) return;
    await consume(r, controller.signal);
    completed = true;
  } catch {
    if (!controller.signal.aborted) online.value = false;
  } finally {
    if (responseStream === controller) {
      responseStream = undefined;
      if (!disposed) {
        clearTimeout(timer);
        timer = setTimeout(refresh, completed ? 0 : 900);
      }
    }
  }
}
function trackScroll() {
  if (list.value)
    away.value = list.value.scrollHeight - list.value.scrollTop - list.value.clientHeight > 80;
}
function bottom(instant = false) {
  list.value?.scrollTo({
    top: list.value.scrollHeight,
    behavior: instant || matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth",
  });
}
function putInComposer(text: string) {
  draft.value = text;
  input.value?.focus();
}
function focusOn(kind: Scope["kind"], id: string, label: string) {
  emit("open");
  scope.value = { kind, id, label };
  emit("clearSelection");
  nextTick(() => input.value?.focus({ preventScroll: true }));
}
defineExpose({
  focusOn,
  releaseScope: () => {
    scope.value = null;
  },
  collapse: () => {
    expanded.value = false;
  },
});
// 初始窄屏抽屉与被收起的对话栏不可见，首次展开时恢复到最近消息。
watch([() => props.panelOpen, () => props.hiddenPanel, expanded], async () => {
  await nextTick();
  if (!away.value && list.value?.clientHeight) bottom(true);
});
function quoteSelection() {
  const selection = props.selectedText;
  if (!selection) return;
  const text = "「" + selection + "」\n" + draft.value;
  if (text.length > 4000) {
    error.value = "引用后超过 4000 字符，请缩短问题或选段。";
    return;
  }
  scope.value = null;
  emit("clearSelection");
  putInComposer(text);
}
async function copy(message: Message) {
  try {
    await navigator.clipboard.writeText(message.content);
    copied.value = message.id;
  } catch {
    error.value = "复制失败，请直接选择文字复制。";
  }
}
function visibleMessage(message: Message) {
  if (
    message.status === "failed" &&
    /模型结构化字段校验失败|下一次请求将附带|模型输出未通过内容约束/.test(message.content)
  )
    return "上次回复未完成，可直接重新提问。";
  return message.content;
}
function retry(index: number) {
  const user = messages.value
    .slice(0, index)
    .reverse()
    .find((m) => m.role === "user");
  if (user) {
    void submitMessage(user.content, true, user.context?.scope);
  }
}
const endpoint = "/api/sessions/" + props.sessionId;
let timer: ReturnType<typeof setTimeout>;
let disposed = false,
  sequence = 0;
async function refresh() {
  if (disposed) return;
  const request = ++sequence;
  clearTimeout(timer);
  try {
    const response = await fetch(endpoint + "?task_id=" + props.taskId);
    if (!response.ok) throw new Error("会话读取失败，请刷新重试");
    const data = await response.json();
    if (disposed || request !== sequence) return;
    const current = data.messages;
    otherBusy.value = Boolean(data.active_task_id && data.active_task_id !== props.taskId);
    const firstLoad = !messages.value.length;
    const active: Message | undefined = current.find(
      (m: Message) => m.status === "running" && m.role === "assistant",
    );
    if (!active && streamingId) {
      streamingId = 0;
      responseStream?.abort();
      responseStream = undefined;
      reset();
      emit("activity");
    }
    if (active && !responseStream) void followMessage(active.id);
    const changed = JSON.stringify(messages.value) !== JSON.stringify(current);
    const scroll = firstLoad || !away.value;
    messages.value = current;
    online.value = true;
    if (changed && scroll) {
      await nextTick();
      bottom(firstLoad);
    }
    if (error.value === "会话读取失败，请刷新重试" || error.value === "Failed to fetch") error.value = "";
  } catch (e) {
    if (!disposed && request === sequence) {
      online.value = false;
      error.value = (e as Error).message;
    }
  } finally {
    if (!disposed && request === sequence && !responseStream)
      timer = setTimeout(refresh, working.value || otherBusy.value ? 1000 : 6000);
  }
}
async function cancel() {
  cancelling.value = true;
  try {
    const r = await fetch(endpoint + "/messages/cancel", { method: "POST" });
    if (!r.ok) throw new Error("停止失败，请稍后重试");
    await refresh();
  } catch (e) {
    error.value = (e as Error).message;
  } finally {
    cancelling.value = false;
  }
}
function send() {
  void submitMessage(draft.value);
}
async function submitMessage(content: string, retryPrevious = false, saved?: Scope) {
  if (!content.trim() || working.value || compressing.value || otherBusy.value) return;
  sending.value = true;
  error.value = "";
  failedMessage.value = "";
  if (!retryPrevious) draft.value = "";
  const selected = saved?.kind ? saved : scope.value || props.view;
  try {
    const response = await fetch(endpoint + "/messages?stream=true", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        content,
        task_id: props.taskId,
        scope: {
          kind: selected.kind,
          id: selected.id,
          automatic: saved?.kind ? !!saved.automatic : !scope.value,
        },
      }),
    });
    const data = await response.json();
    if (!response.ok)
      throw new Error(typeof data.detail === "string" ? data.detail : "发送失败，请检查内容");
    await refresh();
    await nextTick();
    bottom();
  } catch (e) {
    if (!draft.value) draft.value = content;
    else failedMessage.value = content;
    error.value = (e as Error).message;
  } finally {
    sending.value = false;
  }
}
function keydown(e: KeyboardEvent) {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
    e.preventDefault();
    send();
  }
}
onMounted(refresh);
onUnmounted(() => {
  disposed = true;
  responseStream?.abort();
  reset();
  clearTimeout(timer);
});
</script>

<template>
  <aside :class="['chat-pane', { 'chat-expanded': expanded }]" aria-label="研究会话">
    <header class="chat-header">
      <MessageSquare :size="17" /><b>研究对话</b>
      <span v-if="!online" role="status">连接中断</span>
      <ChatMemory
        v-if="messages.length"
        :task-id="taskId"
        :count="messages.length"
        :disabled="working || otherBusy"
        @busy="compressing = $event"
      />
      <button
        class="icon-button expand-chat"
        :aria-label="expanded ? '收起对话区' : '展开对话区'"
        @click="expanded = !expanded"
      >
        <Minimize2 v-if="expanded" :size="16" /><Maximize2 v-else :size="16" />
      </button>
      <button class="icon-button close-chat" aria-label="关闭对话" @click="emit('close')">
        <X :size="18" />
      </button>
    </header>
    <div
      class="chat-messages"
      ref="list"
      role="log"
      aria-label="会话消息"
      aria-live="polite"
      aria-relevant="additions text"
      @scroll="trackScroll"
    >
      <article
        v-for="(message, index) in messages"
        :key="message.id"
        :class="['chat-message', message.role, message.status]"
      >
        <div class="message-label">
          <span>{{
            message.role === "user"
              ? "你"
              : message.context?.mode === "lookup"
                ? "本地摘录"
                : message.context?.mode === "digest"
                  ? "原文要点"
                  : "知序"
          }}</span>
          <MessageTime
            v-if="message.role === 'assistant'"
            :created="message.created"
            :running="message.status === 'running'"
            :elapsed="message.context?.elapsed_ms"
          />
        </div>
        <div
          v-if="message.role === 'user' && message.context?.scope && !message.context.scope.automatic"
          class="scope-caption"
        >
          <Pin :size="13" /> {{ message.context.scope.label }}
        </div>
        <template v-if="message.status === 'running'">
          <MarkdownReply v-if="partial && message.id === streamingId" :content="partial" streaming />
          <div v-else class="chat-thinking"><LoaderCircle class="spin" :size="16" />{{ phase }}…</div>
        </template>
        <template v-else-if="message.role === 'assistant'">
          <MarkdownReply :content="visibleMessage(message)" />
          <small v-if="message.context?.partial">{{
            message.status === "cancelled" ? "已停止生成。" : "回复中断，以上片段尚未完成核验。"
          }}</small>
        </template>
        <template v-else
          ><p>{{ message.content }}</p>
          <MessageTime :created="message.created"
        /></template>
        <details
          v-if="
            message.context?.mode === 'planning' &&
            (message.context.suggestions?.length || message.context.web_sources?.length)
          "
          class="chat-sources"
        >
          <summary>选题记录与资料</summary>
          <div v-for="item in message.context.suggestions" :key="item.title" class="source-card">
            <strong>{{ item.title }}</strong>
            <p>{{ item.focus }}</p>
          </div>
          <a
            v-for="source in message.context.web_sources"
            :key="source.url"
            class="topic-source"
            :href="safeWebUrl(source.url)"
            target="_blank"
            rel="noopener noreferrer"
            >{{ source.title }}</a
          >
        </details>
        <details v-if="message.evidence_ids.length" class="chat-sources">
          <summary><Quote :size="12" />参考依据 · {{ message.evidence_ids.length }} 条</summary>
          <template v-if="message.context?.sources?.length">
            <div class="source-card" v-for="source in message.context.sources" :key="source.id">
              <strong>{{ source.title }}</strong>
              <small
                >{{ source.kind === "block" ? "原文块" : "抽取证据" }} ·
                {{ source.page ? "第 " + source.page + " 页" : "摘要" }}</small
              >
              <blockquote>{{ source.quote }}</blockquote>
              <button
                class="plain"
                @click="
                  emit('cite', {
                    id: source.id,
                    taskId: message.task_id,
                    source,
                  })
                "
              >
                定位原文 <ArrowUpRight :size="14" />
              </button>
            </div>
          </template>
          <div v-else class="chat-citations">
            <button
              v-for="(id, i) in message.evidence_ids"
              :key="id"
              @click="emit('cite', { id, taskId: message.task_id })"
            >
              查看原文 {{ i + 1 }}
            </button>
          </div>
        </details>
        <div
          v-if="message.role === 'assistant' && message.status !== 'running'"
          class="chat-message-footer"
        >
          <button
            v-if="message.context?.target?.kind"
            class="plain chat-location"
            @click="emit('locate', message.context.target)"
          >
            <BookOpen :size="13" /><span>{{ message.context.target.label }}</span>
          </button>
          <button
            v-if="message.status === 'completed'"
            class="plain"
            @click="copy(message)"
            :aria-label="copied === message.id ? '已复制回复' : '复制回复'"
          >
            <Copy :size="13" />{{ copied === message.id ? "已复制" : "复制" }}
          </button>
          <button
            v-else
            class="plain"
            :disabled="working || compressing || otherBusy"
            @click="retry(index)"
          >
            重新提问
          </button>
        </div>
      </article>
    </div>
    <button v-if="away" class="chat-jump" @click="bottom()"><ArrowDown :size="14" />回到最新消息</button>
    <div v-if="error" class="chat-error" role="alert">
      {{ error
      }}<button v-if="failedMessage" :title="failedMessage" @click="submitMessage(failedMessage, true)">
        重试上一条</button
      ><button
        v-else
        @click="
          error = '';
          refresh();
        "
      >
        重新连接
      </button>
    </div>
    <form class="chat-composer" @submit.prevent="send">
      <div class="scope-row" v-if="scope">
        <Pin :size="14" /><span :title="scope.label">{{ scope.label }}</span>
        <button type="button" class="icon-button" aria-label="清除讨论范围" @click="scope = null">
          <X :size="15" />
        </button>
      </div>
      <button v-if="selectedText" class="selection-quote" type="button" @click="quoteSelection">
        <Quote :size="14" />引用所选文字 · {{ selectedText.length }} 字
      </button>
      <textarea
        ref="input"
        id="followup"
        aria-label="输入问题"
        v-model="draft"
        maxlength="4000"
        rows="2"
        :placeholder="otherBusy ? '其他版本正在回复' : '发消息…'"
        @keydown="keydown"
      ></textarea>
      <footer>
        <button
          v-if="working && !sending"
          class="primary"
          type="button"
          :disabled="cancelling"
          @click="cancel"
          aria-label="停止回复"
        >
          <Square :size="14" />
        </button>
        <button
          v-else
          class="primary"
          :disabled="working || otherBusy || compressing || !draft.trim()"
          aria-label="发送追问"
          title="Enter 发送，Shift + Enter 换行"
        >
          <ArrowUp :size="18" />
        </button>
      </footer>
    </form>
  </aside>
</template>
