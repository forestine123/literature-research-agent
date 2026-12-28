<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch, nextTick, toRefs, reactive } from "vue";
import { evidenceLabel, useReadingContext, type Scope } from "./readingContext";
import Connections from "./Connections.vue";
import ProjectList from "./ProjectList.vue";
import { useProjects, type Project, type ProjectData, type DraftDialogue } from "./useProjects";
import ChatPane from "./ChatPane.vue";
import TopicPane, { type TopicForm, type TopicChanges } from "./TopicPane.vue";
import ExecutionTrace from "./ExecutionTrace.vue";
import RunStatus from "./RunStatus.vue";
import ResearchPeriod from "./ResearchPeriod.vue";
import ResearchMaterials from "./ResearchMaterials.vue";
import {
  allSources,
  currentYear,
  isSource,
  paperLimit,
  paperCountIssue,
  periodIssue,
  type DraftPdf,
} from "./researchFilters";
import {
  Plus,
  Settings2,
  FileText,
  Check,
  Download,
  Square,
  Pause,
  Play,
  RotateCcw,
  ChevronRight,
  ExternalLink,
  PanelLeft,
  MessageSquare,
  ArrowUp,
  SlidersHorizontal,
  ChevronDown,
  X,
  Pencil,
  List,
  Library,
  BookOpen,
  PanelRight,
  Target,
  Quote,
} from "lucide-vue-next";
import DOMPurify from "dompurify";

type Data = Record<string, any>;
const conversation = ref<Data | null>(null),
  parentSession = ref(""),
  sessionTitle = ref("");
const current = ref<Data | null>(null),
  events = ref<Data[]>([]);
function toggleFocus() {
  showFocus.value = !showFocus.value || Boolean(focus.value);
  if (showFocus.value) nextTick(() => document.getElementById("focus")?.focus());
}
function closeMenu(event: FocusEvent) {
  const menu = event.currentTarget as HTMLDetailsElement;
  if (!menu.contains(event.relatedTarget as Node | null)) menu.open = false;
}
function jumpSection(event: Event) {
  const picker = event.target as HTMLSelectElement;
  navigateArtifact({ target: "report", section: picker.value });
  picker.value = "";
}
const settingsOpen = ref(false),
  tab = ref("report"),
  busy = ref(false),
  notice = ref(""),
  error = ref("");
// 文件池与本次勾选分开，切换来源或撤销只改变勾选状态。
const uploads = ref<DraftPdf[]>([]);
function blankResearch() {
  return {
    topic: "",
    focus: "",
    yearFrom: currentYear() - 9,
    yearTo: currentYear(),
    maxPapers: 5,
    sources: [...allSources],
    exclude: "",
    required: false,
    selectedIds: [] as string[],
  };
}
const research = reactive(blankResearch());
const {
  topic,
  focus,
  yearFrom,
  yearTo,
  maxPapers,
  sources,
  exclude,
  required,
  selectedIds,
} = toRefs(research);
const sideExpanded = ref(false);
const vectorQuery = ref(""),
  hits = ref<Data[]>([]),
  selectedEvidence = ref(""),
  showAdvanced = ref(false);
let stream: EventSource | null = null;
const connection = ref("connecting");
let selectionSequence = 0;
let refreshSequence = 0;
let fallbackTimer: ReturnType<typeof setInterval>;
let polling = false;
const stages = [
  { id: "search", name: "文献检索" },
  { id: "read", name: "渐进阅读" },
  { id: "analyse", name: "综合分析" },
  { id: "outline", name: "章节大纲" },
  { id: "write", name: "证据写作" },
];
const hideChat = ref(false);
const topicSession = ref(0);
const localYear = ref(currentYear());
function refreshYear() {
  localYear.value = currentYear();
}
const yearIssue = computed(() =>
  sources.value.length ? periodIssue(yearFrom.value, yearTo.value, localYear.value) : "",
);
// 仅使用 PDF 时，保留草稿中正在输入的年份，但不让不完整的检索范围进入请求。
function rawNumber(value: unknown) {
  // number 输入框清空后 Vue 传入空串。对话协议以 null 表示缺失，不能把空串变成 0。
  return typeof value === "number" ? value : Number.NaN;
}
const queryYears = computed(() => {
  const from = yearFrom.value,
    to = yearTo.value;
  return !sources.value.length && periodIssue(from, to, localYear.value)
    ? { year_from: localYear.value - 9, year_to: localYear.value }
    : { year_from: Number(from), year_to: Number(to) };
});
const hasSelection = computed(() => sources.value.length > 0 || selectedIds.value.length > 0);
// 保留输入原值，切换 PDF 时只更新可用篇数和校验提示。
const countIssue = computed(() =>
  sources.value.length ? paperCountIssue(maxPapers.value, selectedIds.value.length) : "",
);
const searchOptions = computed(() => ({
  sources: [...sources.value],
  max_papers: rawNumber(maxPapers.value),
  exclude: exclude.value
    .split(/[,，]/)
    .map((x) => x.trim())
    .filter(Boolean),
  fulltext_required: required.value,
}));
const topicForm = computed<TopicForm>(() => ({
  ...searchOptions.value,
  selected_upload_ids: [...selectedIds.value],
  uploads: uploads.value.map(({ id, name }) => ({ id, name })),
}));

type Research = ReturnType<typeof blankResearch>;
type Field = keyof Research;
const fieldLabels: Record<Field, string> = {
  topic: "主题",
  focus: "关注点",
  yearFrom: "起始年份",
  yearTo: "结束年份",
  maxPapers: "论文数量",
  sources: "来源",
  exclude: "排除词",
  required: "全文要求",
  selectedIds: "所选 PDF",
};
const fields = Object.keys(fieldLabels) as Field[];
// 同步记录每个字段的编辑版本。即使用户在等待期间把输入改回原值，也应保留手动操作。
const revisions = reactive(new Map<Field, number>());
for (const key of fields) {
  watch(
    () => research[key],
    () => revisions.set(key, (revisions.get(key) ?? 0) + 1),
    { deep: true, flush: "sync" },
  );
}
const lastEdit = ref<{ previous: Partial<Research>; versions: Map<Field, number> } | null>(null);
const updatedFields = computed(() =>
  fields
    .filter(
      (key) =>
        lastEdit.value?.previous[key] !== undefined &&
        lastEdit.value.versions.get(key) === revisions.get(key),
    )
    .map((key) => fieldLabels[key]),
);

function patchDraft(patch: Partial<Research>, versions: Map<Field, number>, undo = false) {
  for (const key of fields) {
    if (
      patch[key] == null ||
      revisions.get(key) !== versions.get(key) ||
      JSON.stringify(patch[key]) === JSON.stringify(research[key])
    )
      delete patch[key];
  }
  // 逐字段合并之后再次检查联动约束，避免覆盖用户刚改过的年份或附件。
  if (!undo && periodIssue(patch.yearFrom ?? yearFrom.value, patch.yearTo ?? yearTo.value)) {
    delete patch.yearFrom;
    delete patch.yearTo;
  }
  // 确保旧回复和撤销操作都不能选中已移除的文件，也不能清空全部来源。
  if (patch.selectedIds?.some((id) => !uploads.value.some((file) => file.id === id)))
    delete patch.selectedIds;
  const online = (patch.sources ?? sources.value).length > 0;
  const local = (patch.selectedIds ?? selectedIds.value).length;
  if ((!online && !local) || (online && local >= paperLimit)) {
    delete patch.sources;
    delete patch.selectedIds;
  }
  const changed = Object.keys(patch) as Field[];
  if (!changed.length) return;
  const previous = Object.fromEntries(changed.map((key) => [key, research[key]]));
  Object.assign(research, patch);
  if (patch.focus !== undefined) showFocus.value = Boolean(patch.focus);
  if (changed.some((key) => ["exclude", "required"].includes(key))) {
    showAdvanced.value = true;
    nextTick(() => document.querySelector(".advanced")?.scrollIntoView({ block: "nearest" }));
  }
  return { previous, versions: new Map(revisions) };
}

function boundedInteger(value: number | undefined, min: number, max: number) {
  return value !== undefined && Number.isInteger(value) && value >= min && value <= max
    ? value
    : undefined;
}
function beginFormEdit() {
  const session = topicSession.value;
  const versions = new Map(revisions);
  return (changes: TopicChanges) => {
    if (session !== topicSession.value || current.value) return;
    const selected = changes.upload_ids;
    const selectedIds =
      Array.isArray(selected) && selected.every((id) => uploads.value.some((file) => file.id === id))
        ? [...new Set(selected)]
        : undefined;
    const nextSources =
      Array.isArray(changes.sources) && changes.sources.every(isSource)
        ? [...new Set(changes.sources)]
        : undefined;
    const patch = {
      topic: changes.topic,
      focus: changes.focus,
      yearFrom: changes.year_from,
      yearTo: changes.year_to,
      maxPapers: boundedInteger(changes.max_papers, 1, paperLimit),
      sources: nextSources,
      exclude: changes.exclude?.join("，"),
      required: changes.fulltext_required,
      selectedIds,
    };
    const kept = fields.filter((key) => patch[key] != null && revisions.get(key) !== versions.get(key));
    const applied = patchDraft(patch, versions);
    if (applied) lastEdit.value = applied;
    return kept.map((key) => fieldLabels[key]);
  };
}

function undoFormEdit() {
  const change = lastEdit.value;
  if (change) patchDraft(change.previous, change.versions, true);
  lastEdit.value = null;
}

function applyTopic(suggestion: { title: string; focus: string }) {
  beginFormEdit()({ topic: suggestion.title, focus: suggestion.focus });
  chatOpen.value = false;
  nextTick(() => {
    const editor = document.getElementById("topic");
    editor?.focus({ preventScroll: true });
    editor?.scrollIntoView({ block: "nearest" });
  });
}
const compact = ref(false),
  chatOpen = ref(false),
  editingTitle = ref(false),
  showFocus = ref(false);
const activeSettings = ref<InstanceType<typeof Connections> | null>(null);
const titleField = ref<HTMLInputElement | null>(null);
const shortDate = (date: string) =>
  new Date(date).toLocaleDateString("zh-CN", { month: "numeric", day: "numeric" });
function openChat() {
  chatOpen.value = window.matchMedia("(max-width: 960px)").matches;
  hideChat.value = false;
}
function toggleSidebar() {
  if (window.matchMedia("(max-width: 1080px)").matches) sideExpanded.value = !sideExpanded.value;
  else compact.value = !compact.value;
}
function editTitle() {
  sessionTitle.value = conversation.value?.title || "";
  editingTitle.value = true;
  nextTick(() => titleField.value?.select());
}
const labels: Record<string, string> = {
  queued: "等待中",
  running: "调研中",
  completed: "已完成",
  failed: "待处理",
  interrupted: "已中断",
  paused: "已暂停",
  cancelled: "已取消",
  cancelling: "正在停止",
};
const levels: Record<string, string> = {
  abstract: "摘要阅读",
  fulltext: "全文已解析",
  unavailable: "未取得全文",
};
const state = computed(() => current.value?.state || {});
// 部分阅读属于正常流程。新旧任务都按结构化数据展示覆盖情况，保留真正的异常。
const runWarnings = computed(() =>
  [...new Set<string>([
    ...(state.value.warnings || []),
    ...(state.value.papers || []).flatMap(
      (paper: Data) => state.value.readings?.[paper.id]?.warnings || [],
    ),
  ])].filter(
    (note) => !/^全文共\s*\d+\s*块，本轮分析\s*\d+\s*块/.test(note),
  ),
);
const readingCoverage = computed(() =>
  (state.value.papers || []).flatMap((paper: Data, index: number) => {
    const reading = state.value.readings?.[paper.id];
    const total = reading?.blocks?.length;
    if (!total || !reading.analysed_blocks?.length) return [];
    return [{ id: paper.id, number: index + 1, read: reading.analysed_blocks.length, total }];
  }),
);
const chat = ref<InstanceType<typeof ChatPane> | null>(null);
const selectedText = ref("");
const reportTitles = computed(() =>
  state.value.report
    ? [...String(state.value.report).matchAll(/^##[ \t]+(.+)$/gm)]
        .map((match) => match[1].trim())
        .filter((title) => !["证据索引", "参考文献"].includes(title))
    : (state.value.sections || []).map((s: Data) => s.title),
);
const { reading, trackReading, pickReading, focusEvidence } = useReadingContext(
  tab,
  current,
  reportTitles,
);
watch(tab, () => {
  chat.value?.releaseScope();
  selectedText.value = "";
});
function showTarget(target: Scope) {
  chatOpen.value = false;
  chat.value?.collapse();
  if (target.kind === "evidence") return viewEvidence(target.id);
  if (target.kind === "block") {
    const hit = hits.value.find((h) => "B-" + h.paper_id + "-" + h.block_id === target.id);
    if (hit) return viewEvidence("chat-hit-" + hits.value.indexOf(hit));
    const paper = state.value.papers?.find((p: Data) => target.id.startsWith("B-" + p.id + "-"));
    if (paper)
      return chatCitation({
        id: target.id,
        taskId: current.value!.id,
        source: { kind: "block", paper_id: paper.id, block_id: target.id.slice(paper.id.length + 3) },
      });
  }
  const dest = {
    library: "papers",
    index: "evidence",
    process: "process",
    paper: "papers",
    section: "report",
    report: "report",
    block: "evidence",
  }[target.kind];
  navigateArtifact({
    target: dest,
    paperId: target.kind === "paper" ? target.id : undefined,
    section: target.kind === "section" ? target.id : undefined,
  });
}
function hitTitle(hit: Data) {
  const paper = state.value.papers?.find((p: Data) => p.id === hit.paper_id);
  const page = hit.page ? "第 " + hit.page + " 页" : "摘要";
  return page + " · " + (paper?.title || hit.paper_id);
}
function selectReportText(event: Event) {
  const selection = window.getSelection();
  const article = event.currentTarget as HTMLElement;
  selectedText.value =
    selection && article.contains(selection.anchorNode) && article.contains(selection.focusNode)
      ? selection.toString().trim().slice(0, 1800)
      : "";
}
const working = computed(() =>
  ["running", "queued", "cancelling"].includes(current.value?.status || ""),
);
function pdfUrl(paperId: string, page?: number) {
  const path = "/api/tasks/" + current.value?.id + "/papers/" + paperId + "/pdf";
  return page ? path + "#page=" + page : path;
}
const rendered = computed(() => {
  // 与 HTML 下载复用同一份排版，只增加本地阅读交互。
  const body = DOMPurify.sanitize(current.value?.report_html || "", {
    RETURN_DOM: true,
    FORBID_TAGS: ["img", "iframe", "video", "audio", "source", "style"],
  });
  if (!(body instanceof HTMLElement)) return "";
  // 文档标题已在上方的工作台标题栏显示。
  if (body.firstElementChild?.tagName === "H1") body.firstElementChild.remove();
  const table = Array.from(body.querySelectorAll("table")).find(
    (t) => t.tHead?.rows[0]?.cells[1]?.textContent?.trim() === "方法",
  );
  if (table?.tBodies[0]) {
    // 跳过没有证据的论文后，表格行号和文献库下标可能不同。
    const normalize = (s: string) => s.trim().replace(/\s+/g, " ");
    for (const row of Array.from(table.tBodies[0].rows)) {
      const title = row.cells[0];
      const name = normalize(title?.textContent || "");
      if (!title || !name) continue;
      const paper = state.value.papers?.find((p: Data) => normalize(p.title) === name);
      if (!paper || state.value.readings?.[paper.id]?.level !== "fulltext") continue;
      const link = document.createElement("a");
      link.href = pdfUrl(paper.id);
      link.target = "_blank";
      link.rel = "noopener";
      link.className = "original-pdf";
      link.textContent = "查看 PDF";
      link.setAttribute("aria-label", "查看 PDF · " + paper.title);
      title.append(document.createElement("br"), link);
    }
  }
  return body.innerHTML;
});
const totals = computed(
  () =>
    Object.values(state.value.usage || {}).reduce(
      (a: any, v: any) => ({
        calls: a.calls + v.calls,
        tokens: a.tokens + v.input_tokens + v.output_tokens,
      }),
      { calls: 0, tokens: 0 },
    ) as { calls: number; tokens: number },
);
async function api(path: string, options: RequestInit = {}) {
  const res = await fetch("/api" + path, {
    ...options,
    headers:
      options.body instanceof FormData
        ? options.headers
        : { "Content-Type": "application/json", ...options.headers },
  });
  const data = await res.json();
  if (!res.ok)
    throw Object.assign(
      new Error(typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail)),
      {
        status: res.status,
      },
    );
  return data;
}
async function action(fn: () => Promise<void>) {
  error.value = "";
  busy.value = true;
  try {
    await fn();
  } catch (e) {
    error.value = (e as Error).message;
  } finally {
    busy.value = false;
  }
}
const topicView = ref<{ disconnect: () => void } | null>(null);
const draftDialogue = ref<DraftDialogue>({ turns: [], chatDraft: "" });
const snapshot = () => ({ research: { ...research, uploads: uploads.value }, ...draftDialogue.value });
const isDirty = () =>
  Boolean(
    draftDialogue.value.turns.length ||
    draftDialogue.value.chatDraft.trim() ||
    draftDialogue.value.pendingQuestion ||
    uploads.value.length ||
    JSON.stringify(research) !== JSON.stringify(blankResearch()),
  );
const {
  projects,
  trash,
  trashOpen,
  draft,
  saving,
  saveError,
  conflict,
  refreshList,
  upsert,
  attach,
  flush,
  failed,
} = useProjects(api, snapshot, isDirty);
const activeProject = computed(
  () => current.value?.session_id || parentSession.value || draft.value?.id || "",
);
const projectKey = computed(
  () => (draft.value?.id || parentSession.value || "new") + "-" + topicSession.value,
);
const activeRoute = ref("");

function setRoute(route: string) {
  activeRoute.value = route;
  localStorage.setItem("litresearch-route", route);
  if (!settingsOpen.value) history.replaceState(null, "", "#" + route);
}

async function prepareNavigation() {
  await flush();
  // 切换项目只断开当前浏览器的订阅，后台对话仍可在返回时继续接收。
  topicView.value?.disconnect();
  cancelUploads();
}

function showDraft(project: ProjectData) {
  resetWorkspace();
  parentSession.value = project.parent_id || "";
  const state = project.state;
  const stored = state?.research;
  if (stored) {
    const restored = blankResearch();
    for (const key of fields) {
      if (stored[key] !== undefined && stored[key] !== null)
        Object.assign(restored, { [key]: stored[key] });
    }
    uploads.value = Array.isArray(stored.uploads) ? stored.uploads : [];
    restored.selectedIds = restored.selectedIds.filter((id) =>
      uploads.value.some((file) => file.id === id),
    );
    Object.assign(research, restored);
    showFocus.value = Boolean(restored.focus);
    showAdvanced.value = Boolean(restored.exclude || restored.required);
  }
  draftDialogue.value = {
    turns: state?.turns || [],
    chatDraft: state?.chatDraft || "",
    pendingQuestion: state?.pendingQuestion || "",
  };
  attach(project);
  setRoute("project/" + project.id);
  nextTick(() => document.querySelector(".home-scroll")?.scrollTo({ top: 0 }));
}
async function openBlank() {
  const project = await api("/projects", { method: "POST" });
  showDraft(project);
}
function newTask() {
  if (busy.value) return;
  void action(async () => {
    await prepareNavigation();
    trashOpen.value = false;
    sideExpanded.value = false;
    if (!parentSession.value && draft.value && !draft.value.dirty && !isDirty()) return;
    await openBlank();
  });
}
async function loadProject(id: string, force = false) {
  if (!force && draft.value?.id === id) {
    sideExpanded.value = false;
    setRoute("project/" + id);
    return;
  }
  if (!force) await prepareNavigation();
  const project: ProjectData | null = await api("/projects/" + id).catch((e) => {
    if (e.status === 404 || e.status === 410) return null;
    throw e;
  });
  if (!project) {
    // 追加草稿启动后，原草稿 ID 成为任务 ID，旧书签仍可定位相应版本。
    if (force) attach(null);
    return selectTask(id);
  }
  if (project.deleted_at) return openBlank();
  if (project.latest_task_id) {
    if (force) attach(null);
    await selectTask(project.latest_task_id);
  } else showDraft(project);
}
function openProject(project: Project) {
  if (busy.value) return;
  void action(async () => {
    if (project.latest_task_id) await selectTask(project.latest_task_id);
    else await loadProject(project.id);
  });
}

function toggleTrash() {
  void action(async () => {
    trashOpen.value = !trashOpen.value;
    await refreshList();
  });
}

async function changeTitle(id: string, title: string) {
  await flush();
  const updated = await api("/projects/" + id, {
    method: "PUT",
    body: JSON.stringify({ title: title.trim() }),
  });
  const revised = upsert(updated);
  if (draft.value?.id === id) {
    if (draft.value.revision !== revised.revision) failed({ status: 409 });
    else draft.value = revised;
  }
  if (current.value?.session_id === id && conversation.value) {
    conversation.value.title = updated.title;
    sessionTitle.value = updated.title;
    editingTitle.value = false;
  }
}

function removeProject(item: Project) {
  if (busy.value) return;
  void action(async () => {
    const active = activeProject.value === item.id;
    // 删除可能因调研或回复尚在运行被拒绝。在成功前保留当前连接。
    await flush();
    upsert(await api("/projects/" + item.id, { method: "DELETE" }));
    if (active) {
      topicView.value?.disconnect();
      resetWorkspace();
      await openBlank();
    }
  });
}
function restoreProject(item: Project) {
  void action(async () => {
    await flush();
    upsert(await api("/projects/" + item.id + "/restore", { method: "POST" }));
    trashOpen.value = false;
  });
}

async function refreshTask(id: string) {
  const selection = selectionSequence;
  const refresh = ++refreshSequence;
  const value = await api("/tasks/" + id);
  if (selection !== selectionSequence || refresh !== refreshSequence || current.value?.id !== id) return;
  if (value.updated < current.value.updated) return;
  current.value = value;
}
async function selectTask(id: string) {
  await prepareNavigation();
  const sequence = ++selectionSequence;
  sideExpanded.value = false;
  const selected = await api("/tasks/" + id).catch((err) => {
    if (err.status !== 404) throw err;
    // 旧书签或浏览器缓存可能指向工作台已经不再提供的任务。
    if (sequence === selectionSequence) {
      localStorage.removeItem("litresearch-task");
      return openBlank().then(() => null);
    }
    return null;
  });
  if (!selected) return;
  if (sequence !== selectionSequence) return;
  const session = await api("/sessions/" + selected.session_id + "?include_messages=false");
  if (sequence !== selectionSequence) return;
  stream?.close();
  connection.value = "connecting";
  editingTitle.value = false;
  chatOpen.value = false;
  cancelUploads();
  attach(null);
  parentSession.value = "";
  const previousTab = current.value?.id === id ? tab.value : null;
  current.value = selected;
  conversation.value = session;
  sessionTitle.value = conversation.value!.title;
  events.value = [];
  tab.value = previousTab || (working.value && !selected.state.report ? "process" : "report");
  selectedEvidence.value = "";
  selectedText.value = "";
  vectorQuery.value = "";
  hits.value = [];
  localStorage.setItem("litresearch-task", id);
  setRoute("task/" + id);
  const taskStream = new EventSource("/api/tasks/" + id + "/events");
  stream = taskStream;
  const active = () => stream === taskStream && current.value?.id === id && sequence === selectionSequence;
  let cursor = 0;
  let scheduled: ReturnType<typeof setTimeout> | undefined;
  let refreshing = false;
  let pending = false;
  // 已保存的历史事件只填时间线。合并同一批检查点，避免并发拉取整份全文。
  function requestUpdate() {
    pending = true;
    if (refreshing || scheduled) return;
    scheduled = setTimeout(async () => {
      scheduled = undefined;
      if (!active()) return;
      refreshing = true;
      pending = false;
      try {
        await refreshTask(id);
      } catch {
        if (active()) connection.value = "reconnecting";
      } finally {
        refreshing = false;
        if (pending && active()) requestUpdate();
      }
    }, 80);
  }
  taskStream.onopen = () => {
    if (active()) connection.value = "connected";
  };
  taskStream.addEventListener("progress", (e) => {
    if (!active()) return;
    const item = JSON.parse((e as MessageEvent).data);
    if (item.id <= cursor) return;
    cursor = item.id;
    events.value.push(item);
    if (item.at <= selected.updated) return;
    if (item.kind === "usage") current.value!.state.usage = item.detail;
    if (["checkpoint", "stage"].includes(item.kind)) requestUpdate();
  });
  taskStream.addEventListener("done", (e) => {
    taskStream.close();
    clearTimeout(scheduled);
    pending = false;
    if (!active()) return;
    connection.value = "complete";
    const { status } = JSON.parse((e as MessageEvent).data);
    if (selected.status === status && selected.updated === current.value!.updated) return;
    refreshTask(id).catch(() => {
      if (active()) connection.value = "reconnecting";
    });
    refreshList().catch(() => {});
    api("/sessions/" + current.value!.session_id + "?include_messages=false")
      .then((value) => {
        if (active()) conversation.value = value;
      })
      .catch(() => {});
  });
  taskStream.onerror = () => {
    if (active()) connection.value = "reconnecting";
  };
}
function resetWorkspace() {
  attach(null);
  draftDialogue.value = { turns: [], chatDraft: "" };
  cancelUploads();
  topicSession.value++;
  lastEdit.value = null;
  hideChat.value = false;
  selectionSequence++;
  parentSession.value = "";
  conversation.value = null;
  uploads.value = [];
  Object.assign(research, blankResearch());
  showFocus.value = false;
  sideExpanded.value = false;
  chatOpen.value = false;
  showAdvanced.value = false;
  stream?.close();
  current.value = null;
  events.value = [];
  localStorage.removeItem("litresearch-task");
  error.value = "";
  notice.value = "";
}
async function start() {
  if (formBusy.value) return;
  refreshYear();
  if (yearIssue.value || countIssue.value || !hasSelection.value) {
    const control = yearIssue.value
      ? ".year-range input"
      : countIssue.value
        ? ".count-control input"
        : ".online input";
    document.querySelector<HTMLElement>(control)?.focus();
    return;
  }
  await action(async () => {
    if (topic.value.trim().length < 2) throw new Error("研究主题至少需要两个字符");
    await flush();
    if (!draft.value) throw new Error("请先新建调研项目。");
    const result = await api("/tasks", {
      method: "POST",
      body: JSON.stringify({
        ...(parentSession.value ? { session_id: parentSession.value } : {}),
        draft_id: draft.value.id,
        draft_revision: draft.value.revision,
        topic: topic.value,
        focus: focus.value,
        mode: "live",
        ...searchOptions.value,
        include_online: Boolean(sources.value.length),
        max_papers:
          !sources.value.length && paperCountIssue(maxPapers.value, 0)
            ? blankResearch().maxPapers
            : maxPapers.value,
        exclude: sources.value.length ? searchOptions.value.exclude : [],
        ...queryYears.value,
        uploads: selectedIds.value,
      }),
    }).catch(async (e) => {
      // 409 也可能只是对话仍在生成，此时应保留连接，等回复落盘再启动。
      if (e.status === 409 && draft.value) {
        const latest = await api("/projects/" + draft.value.id).catch(() => null);
        if (latest && (latest.status !== "draft" || latest.revision !== draft.value.revision)) failed(e);
      }
      throw e;
    });
    attach(null);
    trashOpen.value = false;
    await selectTask(result.id);
    await refreshList();
  });
}
async function renameConversation() {
  if (!sessionTitle.value.trim()) return;
  await action(() => changeTitle(current.value!.session_id, sessionTitle.value));
}
async function continueResearch() {
  if (busy.value || !current.value) return;
  const previous = current.value;
  const request = previous.request;
  const previousIds: string[] = request.uploads ?? [];
  const includeOnline = request.include_online ?? !previousIds.length;
  const files: DraftPdf[] = (previous.upload_files ?? []).filter((file: DraftPdf) =>
    previousIds.includes(file.id),
  );
  const inherited = {
    ...blankResearch(),
    topic: previous.topic,
    focus: request.focus,
    yearFrom: request.year_from,
    yearTo: request.year_to,
    maxPapers: request.max_papers,
    sources: includeOnline ? request.sources.filter(isSource) : [],
    uploads: files,
    selectedIds: files.map((file) => file.id),
    required: request.fulltext_required,
    exclude: request.exclude.join(","),
  };
  await action(async () => {
    const project: ProjectData = await api("/projects/" + previous.session_id + "/versions/draft", {
      method: "POST",
      body: JSON.stringify({ research: inherited }),
    });
    if (current.value?.id !== previous.id) return;
    // 以服务端返回的草稿为准，重复进入时不覆盖用户已修改的表单与对话。
    showDraft(project);
    if (!project.revision && files.length !== previousIds.length)
      uploadIssue.value = "部分 PDF 已不可用，请重新添加。";
  });
}
async function chatCitation(value: { id: string; taskId: string; source?: Data }) {
  chatOpen.value = false;
  chat.value?.collapse();
  await action(async () => {
    if (current.value?.id !== value.taskId) await selectTask(value.taskId);
    if (current.value?.id !== value.taskId) return;
    const source = value.source;
    if (
      source &&
      (source.kind === "block" || !state.value.evidence?.some((e: Data) => e.id === value.id))
    ) {
      const block = state.value.readings?.[source.paper_id]?.blocks?.find(
        (b: Data) => b.id === source.block_id,
      );
      if (!block) throw new Error("这段原文已不在当前版本中，请查看回答下方保存的原文。");
      hits.value = [
        { paper_id: source.paper_id, block_id: block.id, text: block.text, page: block.page },
      ];
      viewEvidence("chat-hit-0");
      return;
    }
    viewEvidence(value.id);
  });
}
async function resume() {
  await action(async () => {
    const id = current.value!.id;
    await api("/tasks/" + id + "/resume", { method: "POST" });
    await selectTask(id);
    await refreshList();
  });
}
async function controlTask(command: "pause" | "cancel") {
  const id = current.value!.id;
  await action(async () => {
    await api("/tasks/" + id + "/" + command, { method: "POST" });
    await refreshTask(id);
    await refreshList();
  });
}
function openSettings() {
  sideExpanded.value = false;
  window.location.hash = "settings";
  settingsOpen.value = true;
}
function closeSettings() {
  window.location.hash = activeRoute.value;
  settingsOpen.value = false;
}
function syncRoute() {
  if (
    settingsOpen.value &&
    window.location.hash !== "#settings" &&
    activeSettings.value?.preventLeaving()
  ) {
    history.replaceState(null, "", "#settings");
    return;
  }
  settingsOpen.value = window.location.hash === "#settings";
  if (!settingsOpen.value && window.location.hash.slice(1) !== activeRoute.value) {
    void action(() => openRoute(window.location.hash.slice(1)));
  }
}
const maxPdfBytes = 30 * 1024 * 1024;
const draggingFiles = ref(false);
const uploadProgress = ref("");
const uploadIssue = ref("");
const formBusy = computed(() => busy.value || !!uploadProgress.value);
let uploadRequest: AbortController | null = null;

function cancelUploads() {
  uploadRequest?.abort();
  uploadRequest = null;
  draggingFiles.value = false;
  uploadIssue.value = "";
  uploadProgress.value = "";
}
function onFileDrag(event: DragEvent) {
  if (!event.dataTransfer?.types.includes("Files")) return;
  event.preventDefault();
  event.dataTransfer.dropEffect = formBusy.value ? "none" : "copy";
  draggingFiles.value = !formBusy.value;
}
function onFileLeave(event: DragEvent) {
  if (!(event.currentTarget as HTMLElement).contains(event.relatedTarget as Node | null))
    draggingFiles.value = false;
}
function onFileDrop(event: DragEvent) {
  draggingFiles.value = false;
  if (!event.dataTransfer?.types.includes("Files")) return;
  event.preventDefault();
  addPdfs(Array.from(event.dataTransfer.files));
}
function removePdf(id: string) {
  uploads.value = uploads.value.filter((file) => file.id !== id);
  if (selectedIds.value.includes(id))
    selectedIds.value = selectedIds.value.filter((value) => value !== id);
  uploadIssue.value = "";
}
async function addPdfs(files: File[]) {
  if (!files.length || formBusy.value || current.value) return;
  if (files.length + uploads.value.length > paperLimit) {
    uploadIssue.value =
      "最多添加 " + paperLimit + " 篇 PDF，还可添加 " + (paperLimit - uploads.value.length) + " 篇。";
    return;
  }
  uploadIssue.value = "";
  const controller = new AbortController();
  uploadRequest = controller;
  const failed: string[] = [];
  for (const [i, file] of files.entries()) {
    uploadProgress.value = "正在添加 " + (i + 1) + " / " + files.length;
    try {
      if (!/\.pdf$/i.test(file.name) && file.type !== "application/pdf") throw new Error("仅支持 PDF");
      if (!file.size) throw new Error("文件为空");
      if (file.size > maxPdfBytes) throw new Error("文件超过 30 MB");
      const form = new FormData();
      form.append("file", file);
      const { id, size } = await api("/uploads", {
        method: "POST",
        body: form,
        signal: controller.signal,
      });
      if (controller.signal.aborted) return;
      // 第一批 PDF 沿用本地调研，用户显式选择混合时不重置在线来源。
      if (!uploads.value.length) sources.value = [];
      uploads.value.push({ id, name: file.name, size: size ?? file.size });
      if (!sources.value.length || selectedIds.value.length < paperLimit - 1)
        selectedIds.value = [...selectedIds.value, id];
    } catch (e) {
      if (controller.signal.aborted) return;
      failed.push(
        file.name +
          "（" +
          (e instanceof TypeError ? "上传失败，请检查连接" : (e as Error).message) +
          "）",
      );
    }
  }
  uploadIssue.value = failed.join("、");
  uploadProgress.value = "";
  uploadRequest = null;
}
async function findEvidence() {
  await action(async () => {
    const taskId = current.value!.id;
    const results = await api(
      "/tasks/" + taskId + "/evidence/search?q=" + encodeURIComponent(vectorQuery.value),
    );
    if (current.value?.id === taskId) hits.value = results;
  });
}
function viewEvidence(id: string) {
  tab.value = "evidence";
  selectedEvidence.value = id;
  nextTick(() => {
    const node = document.getElementById(id);
    if (node) focusEvidence(node);
  });
}
function reportClick(event: MouseEvent) {
  const target = (event.target as HTMLElement).closest("[data-evidence]") as HTMLElement | null;
  if (target?.dataset.evidence) {
    event.preventDefault();
    viewEvidence(target.dataset.evidence);
  }
}
function navigateArtifact(
  value: string | { target: string; paperId?: string; evidenceId?: string; section?: string },
) {
  const target = typeof value === "string" ? value : value.target;
  if (typeof value !== "string" && value.evidenceId) {
    viewEvidence(value.evidenceId);
    return;
  }
  tab.value = target === "comparison" ? "report" : target;
  nextTick(() => {
    const section =
      target === "comparison" ? "文献比较" : typeof value === "string" ? "" : value.section;
    const node =
      typeof value !== "string" && value.paperId
        ? document.getElementById("paper-" + value.paperId)
        : section
          ? Array.from(document.querySelectorAll(".report h2")).find(
              (e) => e.textContent?.trim() === section,
            )
          : null;
    if (node) node.scrollIntoView({ block: "start" });
    else document.querySelector(".content-panel")?.scrollTo({ top: 0 });
  });
}
function safeUrl(url: string) {
  return /^https?:\/\//i.test(url) ? url : undefined;
}
async function openRoute(route: string) {
  const match = route.match(/^(project|task)\/([a-f0-9]{32})$/);
  if (match?.[1] === "task") return selectTask(match[2]);
  if (match?.[1] === "project") return loadProject(match[2]);
  await prepareNavigation();
  await openBlank();
}
onMounted(async () => {
  window.addEventListener("focus", refreshYear);
  fallbackTimer = setInterval(async () => {
    refreshYear();
    if (polling || document.hidden || !current.value || !working.value) return;
    polling = true;
    try {
      await refreshTask(current.value.id);
    } catch {
      connection.value = "reconnecting";
    } finally {
      polling = false;
    }
  }, 8000);
  settingsOpen.value = window.location.hash === "#settings";
  window.addEventListener("hashchange", syncRoute);
  await action(async () => {
    await refreshList();
    const route = settingsOpen.value
      ? localStorage.getItem("litresearch-route") || ""
      : window.location.hash.slice(1);
    await openRoute(route);
  });
});
onUnmounted(() => {
  cancelUploads();
  window.removeEventListener("focus", refreshYear);
  clearInterval(fallbackTimer);
  stream?.close();
  window.removeEventListener("hashchange", syncRoute);
});
</script>

<template>
  <Connections v-if="settingsOpen" ref="activeSettings" @close="closeSettings" />
  <div
    v-show="!settingsOpen"
    class="shell"
    :class="{ compact }"
    @keydown.esc="
      sideExpanded = false;
      chatOpen = false;
    "
  >
    <aside :class="['sidebar', { expanded: sideExpanded }]">
      <div class="brand">
        <img src="/favicon.svg" width="29" height="29" alt="" /><strong>知序</strong>
        <button class="icon-button" aria-label="收起侧栏" @click="toggleSidebar">
          <PanelLeft :size="17" />
        </button>
      </div>
      <button class="new-button" :disabled="busy" @click="newTask"><Plus :size="17" /> 新建调研</button>
      <ProjectList
        :items="trashOpen ? trash : projects"
        :active="activeProject"
        :trash="trashOpen"
        :busy="busy"
        @open="openProject"
        @toggle-trash="toggleTrash"
        @rename="(id, title) => action(() => changeTitle(id, title))"
        @remove="removeProject"
        @restore="restoreProject"
      />
      <button class="sidebar-settings" @click="openSettings">
        <Settings2 :size="18" />模型设置<ChevronRight :size="16" />
      </button>
    </aside>
    <div v-if="sideExpanded" class="scrim nav-scrim" @click="sideExpanded = false"></div>
    <main>
      <header class="topbar">
        <button class="icon-button menu-open" aria-label="展开侧栏" @click="toggleSidebar">
          <PanelLeft :size="19" />
        </button>
        <template v-if="current && conversation">
          <form v-if="editingTitle" class="title-edit" @submit.prevent="renameConversation">
            <input
              id="session-title"
              ref="titleField"
              v-model="sessionTitle"
              aria-label="会话名称"
              maxlength="160"
              required
              @keydown.esc="editingTitle = false"
            />
            <button class="icon-button" aria-label="保存会话名称" :disabled="busy">
              <Check :size="16" />
            </button>
            <button
              type="button"
              class="icon-button"
              aria-label="取消重命名"
              @click="editingTitle = false"
            >
              <X :size="16" />
            </button>
          </form>
          <button
            v-else
            class="session-name"
            aria-label="重命名会话"
            :title="conversation.title"
            @click="editTitle"
          >
            <strong>{{ conversation.title }}</strong
            ><Pencil :size="14" />
          </button>
          <select
            v-if="conversation.tasks.length > 1"
            aria-label="调研版本"
            class="version-picker"
            :value="current.id"
            @change="action(() => selectTask(($event.target as HTMLSelectElement).value))"
          >
            <option
              v-for="(run, i) in conversation.tasks"
              :title="shortDate(run.created) + ' · ' + labels[run.status]"
              :key="run.id"
              :value="run.id"
            >
              版本 {{ conversation.tasks.length - i }}
            </option>
          </select>
          <button
            class="secondary append"
            aria-label="追加调研"
            title="追加调研"
            :disabled="busy"
            @click="continueResearch"
          >
            <Plus :size="16" />追加调研
          </button>
          <button
            class="icon-button chat-dock"
            :aria-label="hideChat ? '显示研究对话' : '收起研究对话'"
            :title="hideChat ? '显示研究对话' : '收起研究对话'"
            :aria-expanded="!hideChat"
            @click="hideChat = !hideChat"
          >
            <PanelRight :size="18" />
          </button>
          <button class="icon-button chat-switch" aria-label="研究对话" @click="chatOpen = !chatOpen">
            <MessageSquare :size="19" />
          </button>
        </template>
        <template v-else>
          <span class="top-label">工作台</span>
          <button class="plain" @click="openSettings"><Settings2 :size="16" />模型设置</button>
          <span class="draft-saving" v-if="saving" role="status">正在保存…</span>
          <button
            class="icon-button chat-dock topic-dock"
            :aria-label="hideChat ? '显示研究对话' : '收起研究对话'"
            :title="hideChat ? '显示研究对话' : '收起研究对话'"
            :aria-expanded="!hideChat"
            @click="hideChat = !hideChat"
          >
            <PanelRight :size="18" />
          </button>
        </template>
      </header>
      <div v-if="busy" class="loading-line" role="status" aria-label="加载中"></div>
      <div v-if="saveError" class="alert error draft-failure" role="alert">
        {{ saveError }}
        <button
          v-if="conflict && draft"
          :disabled="busy"
          @click="action(() => loadProject(draft!.id, true))"
        >
          放弃本页修改，加载最新版
        </button>
        <button v-else :disabled="busy" @click="action(() => flush())">重试保存</button>
      </div>
      <div v-else-if="error" class="alert error" role="alert">
        {{ error }}<button aria-label="关闭错误" @click="error = ''"><X :size="16" /></button>
      </div>
      <div v-if="notice" class="alert" role="status">
        {{ notice }}<button aria-label="关闭提示" @click="notice = ''"><X :size="16" /></button>
      </div>
      <section
        v-if="!current"
        class="detail drafting"
        :inert="busy || !draft"
        :class="{ 'show-chat': chatOpen, 'hide-chat': hideChat }"
      >
        <div
          class="home-scroll"
          :class="{ 'is-dropping': draggingFiles }"
          @dragover="onFileDrag"
          @dragleave="onFileLeave"
          @drop="onFileDrop"
        >
          <section class="welcome">
            <header class="home-heading">
              <h1>{{ parentSession ? "追加调研" : "文献调研" }}</h1>
              <button class="secondary topic-open" @click="openChat" :aria-expanded="chatOpen">
                <MessageSquare :size="16" />研究对话
              </button>
            </header>
            <form class="research-form" @submit.prevent="start">
              <div class="query-box">
                <textarea
                  id="topic"
                  v-model="topic"
                  aria-label="研究主题"
                  placeholder="输入调研主题、研究问题或关键词"
                  rows="3"
                  maxlength="500"
                  minlength="2"
                  required
                  @keydown.ctrl.enter.prevent="
                    ($event.target as HTMLTextAreaElement).form?.requestSubmit()
                  "
                ></textarea>
                <textarea
                  v-if="showFocus || focus"
                  id="focus"
                  aria-label="重点关注"
                  v-model="focus"
                  rows="2"
                  placeholder="重点比较的方法、数据集或结论"
                  maxlength="2000"
                ></textarea>
                <div class="query-actions">
                  <button
                    class="plain"
                    type="button"
                    aria-label="关注点"
                    :aria-pressed="showFocus || !!focus"
                    @click="toggleFocus"
                  >
                    <Target :size="17" />关注点
                  </button>
                  <button
                    class="primary"
                    title="Ctrl + Enter 开始调研"
                    type="submit"
                    :disabled="
                      formBusy || !hasSelection || !!yearIssue || !!countIssue || topic.trim().length < 2
                    "
                  >
                    {{ busy ? "准备中" : "开始调研" }}<ArrowUp :size="17" />
                  </button>
                </div>
              </div>
              <div v-if="sources.length" class="options">
                <ResearchPeriod
                  :last-year="localYear"
                  v-model:start="yearFrom"
                  v-model:end="yearTo"
                />
                <button
                  class="plain advanced-toggle"
                  type="button"
                  @click="showAdvanced = !showAdvanced"
                  :aria-expanded="showAdvanced"
                >
                  <SlidersHorizontal :size="15" />高级选项<ChevronDown :size="15" />
                </button>
                <div v-if="showAdvanced" class="advanced settings-grid">
                  <label>排除词<input v-model="exclude" placeholder="用逗号分隔"
                  /></label>
                  <label class="check-label"
                    ><input type="checkbox" v-model="required" />缺少全文时暂停调研</label
                  >
                </div>
              </div>
            </form>
            <ResearchMaterials
              :key="topicSession"
              v-model:sources="sources"
              v-model:selection="selectedIds"
              v-model:online-limit="maxPapers"
              :count-issue="countIssue"
              :uploads="uploads"
              :progress="uploadProgress"
              :issue="uploadIssue"
              :dragging="draggingFiles"
              :busy="formBusy"
              @add="addPdfs"
              @remove="removePdf"
            />
          </section>
        </div>
        <div v-if="chatOpen" class="scrim chat-scrim" @click="chatOpen = false"></div>
        <TopicPane
          ref="topicView"
          :key="projectKey"
          :project-id="draft?.id || ''"
          :save-before-send="flush"
          :initial-turns="draftDialogue.turns"
          :initial-draft="draftDialogue.chatDraft"
          :initial-pending="draftDialogue.pendingQuestion"
          @draft-change="draftDialogue = $event"
          :topic="topic"
          :focus="focus"
          :year-from="rawNumber(yearFrom)"
          :year-to="rawNumber(yearTo)"
          :form="topicForm"
          :begin-edit="beginFormEdit"
          :updated="updatedFields"
          @undo="undoFormEdit"
          :panel-open="chatOpen"
          :hidden-panel="hideChat"
          :busy="formBusy"
          @close="chatOpen = false"
          @choose="applyTopic"
          @settings="openSettings"
        />
      </section>
      <section v-else class="detail" :class="{ 'show-chat': chatOpen, 'hide-chat': hideChat }">
        <div class="artifact-space">
          <div class="content-toolbar">
            <nav class="tabs" aria-label="调研内容">
              <button
                v-for="item in [
                  { id: 'report', name: '调研报告', icon: BookOpen },
                  { id: 'papers', name: '文献库', count: state.papers?.length, icon: Library },
                  { id: 'evidence', name: '证据索引', count: state.evidence?.length, icon: Quote },
                  { id: 'process', name: '执行过程', icon: List },
                ]"
                :key="item.id"
                :aria-current="tab === item.id ? 'page' : undefined"
                @click="tab = item.id"
              >
                <component :is="item.icon" :size="15" />{{ item.name
                }}<span v-if="item.count">{{ item.count }}</span>
              </button>
            </nav>
            <div class="actions">
              <button
                v-if="working"
                class="secondary task-control"
                aria-label="暂停调研"
                @click="controlTask('pause')"
                :disabled="busy"
              >
                <Pause :size="14" /><span>暂停</span>
              </button>
              <button
                v-if="current.status === 'paused'"
                class="primary task-control"
                aria-label="继续调研"
                @click="resume"
                :disabled="busy"
              >
                <Play :size="14" /><span>继续</span>
              </button>
              <button
                v-if="working || current.status === 'paused'"
                class="secondary task-control cancel-task"
                aria-label="取消调研"
                @click="controlTask('cancel')"
                :disabled="busy"
              >
                <Square :size="13" /><span>取消</span>
              </button>
              <button
                v-if="['failed', 'interrupted'].includes(current.status) || (current.status === 'cancelled' && current.error)"
                class="primary"
                @click="resume"
                :disabled="busy"
              >
                <RotateCcw :size="14" />恢复执行
              </button>
              <details
                v-if="current.status === 'completed' && state.report"
                class="export"
                @keydown.esc="($event.currentTarget as HTMLDetailsElement).open = false"
                @focusout="closeMenu"
              >
                <summary aria-label="导出报告">
                  <Download :size="16" /><span>导出</span><ChevronDown :size="13" />
                </summary>
                <div @click="($event.currentTarget as HTMLElement).closest('details')!.open = false">
                  <a v-if="state.report" :href="'/api/tasks/' + current.id + '/export/pdf'">PDF</a>
                  <a
                    v-if="current.status === 'completed'"
                    :href="'/api/tasks/' + current.id + '/export/md'"
                    >Markdown</a
                  >
                  <a v-if="state.report" :href="'/api/tasks/' + current.id + '/export/html'">HTML</a>
                  <a
                    v-if="current.status === 'completed' && state.papers?.some((p: Data) => state.readings?.[p.id]?.level === 'fulltext')"
                    :href="'/api/tasks/' + current.id + '/export/sources'"
                    >原文 PDF（ZIP）</a
                  >
                  <a
                    v-if="current.status === 'completed'"
                    :href="'/api/tasks/' + current.id + '/export/json'"
                    >JSON</a
                  >
                </div>
              </details>
            </div>
          </div>
          <RunStatus
            v-if="(working && (tab !== 'process' || connection === 'reconnecting')) || current.status === 'paused' || current.status === 'cancelled'"
            :task="current"
            :events="events"
            :connection="connection"
            :show-details="tab !== 'process'"
            @details="tab = 'process'"
          />
          <div v-if="current.error && !['paused', 'cancelled'].includes(current.status)" class="task-error" role="alert">
            {{ current.error }}
          </div>
          <div
            class="content-panel"
            :key="current.id + tab"
            @scroll.passive="trackReading"
            @click="pickReading"
          >
            <div class="document">
              <header class="document-head" v-if="tab === 'report'">
                <h1>{{ current.topic }}</h1>
                <div class="metadata">
                  <span v-if="current.request.include_online ?? !current.request.uploads?.length"
                    >{{ current.request.year_from }} – {{ current.request.year_to }}</span
                  >
                  <span v-if="current.request.uploads?.length"
                    >{{ current.request.uploads.length }} 篇 PDF</span
                  >
                  <span>{{ new Date(current.created).toLocaleDateString("zh-CN") }}</span>
                  <span :class="['state-dot', current.status]">{{ labels[current.status] }}</span>
                  <select
                    v-if="reportTitles.length"
                    aria-label="章节目录"
                    value=""
                    @change="jumpSection"
                  >
                    <option value="" disabled>章节目录</option>
                    <option v-for="title in reportTitles" :key="title" :value="title">
                      {{ title }}
                    </option>
                  </select>
                </div>
              </header>
              <template v-if="tab === 'report'"
                ><article
                  v-if="state.report"
                  class="report"
                  @mouseup="selectReportText"
                  @keyup="selectReportText"
                  @click="reportClick"
                  v-html="rendered"
                ></article>
                <div v-else-if="state.sections?.length" class="report">
                  <div v-for="section in state.sections" :key="section.title">
                    <h2>{{ section.title }}</h2>
                    <p v-for="p in section.paragraphs">
                      {{ p.text }}
                      <button class="citation" v-for="id in p.evidence_ids" @click="viewEvidence(id)">
                        {{ evidenceLabel(state.evidence, id) }}
                      </button>
                    </p>
                  </div>
                </div>
                <div v-else-if="!state.outline?.sections?.length" class="empty-panel">
                  <div class="empty-icon"><FileText :size="32" /></div>
                  <h3>{{ working ? "正在为报告准备证据" : "报告尚未生成" }}</h3>
                  <button class="text-button" @click="tab = 'process'">
                    查看当前进度 <ChevronRight :size="15" />
                  </button>
                </div>
                <div v-if="state.outline && !state.report" class="outline-preview">
                  <h3>章节大纲</h3>
                  <div v-for="(s, i) in state.outline.sections">
                    <span>0{{ Number(i) + 1 }}</span
                    >{{ s.title }}<small>{{ s.evidence_ids.length }} 条证据</small>
                  </div>
                </div></template
              >
              <template v-if="tab === 'papers'">
                <div
                  v-for="(paper, i) in state.papers"
                  :key="paper.id"
                  :id="'paper-' + paper.id"
                  class="paper-card"
                  data-material="paper"
                  :data-key="paper.id"
                  :data-label="paper.title"
                >
                  <span class="paper-number">{{ String(Number(i) + 1).padStart(2, "0") }}</span>
                  <div>
                    <div class="paper-tags">
                      <span v-if="paper.year">{{ paper.year }}</span
                      ><span v-if="paper.local_file">上传 PDF</span
                      ><span v-for="source in paper.sources" :key="source">{{ source }}</span
                      ><span v-if="paper.web_discovered">联网检索</span
                      ><span class="level">{{
                        state.readings?.[paper.id]?.warnings?.includes("摘要筛选不相关")
                          ? "已筛除（主题不符）"
                          : levels[state.readings?.[paper.id]?.level] || "等待读取"
                      }}</span>
                    </div>
                    <h3>
                      <a
                        v-if="safeUrl(paper.url)"
                        :href="safeUrl(paper.url)"
                        target="_blank"
                        rel="noopener"
                        >{{ paper.title }} <ExternalLink :size="13" /></a
                      ><span v-else>{{ paper.title }}</span>
                    </h3>
                    <p v-if="paper.authors?.length" class="authors">
                      {{ paper.authors.join(" · ") }}
                    </p>
                    <p v-if="paper.abstract" class="abstract">{{ paper.abstract }}</p>
                    <div class="paper-meta">
                      <a
                        v-if="state.readings?.[paper.id]?.level === 'fulltext'"
                        class="text-button"
                        :href="pdfUrl(paper.id)"
                        target="_blank"
                        rel="noopener"
                        ><FileText :size="14" /> 查看原文 PDF</a
                      >
                      <a
                        v-if="state.readings?.[paper.id]?.level === 'fulltext'"
                        class="text-button"
                        :href="pdfUrl(paper.id) + '?download=true'"
                        ><Download :size="14" /> 下载全文</a
                      >
                      <button class="text-button" @click="chat?.focusOn('paper', paper.id, paper.title)">
                        问这篇论文
                      </button>
                    </div>
                  </div>
                </div>
                <details v-if="state.skipped_papers?.length" class="skipped-papers">
                  <summary>未纳入的候选文献（{{ state.skipped_papers.length }}）</summary>
                  <article v-for="item in state.skipped_papers" :key="item.id">
                    <strong>{{ item.title }}</strong>
                    <p>{{ item.kind === "excluded" ? "主题筛除" : "未取得全文" }} · {{ item.reason }}</p>
                  </article>
                </details>
                <p v-if="!state.papers?.length" class="muted">尚未取得可用全文。</p></template
              >
              <template v-if="tab === 'evidence'"
                ><div class="panel-title">
                  <h3>原文检索</h3>
                  <span>{{ state.vector_mode === "semantic" ? "语义检索" : "词项检索" }}</span>
                </div>
                <form class="evidence-search" @submit.prevent="findEvidence">
                  <Search :size="17" /><input
                    aria-label="搜索原文证据"
                    v-model="vectorQuery"
                    placeholder="在已索引的论文片段中搜索…"
                    required
                  /><button class="secondary" :disabled="busy">检索片段</button>
                </form>
                <div
                  v-for="(hit, i) in hits"
                  :id="'chat-hit-' + i"
                  :key="hit.paper_id + hit.block_id"
                  class="hit"
                  data-material="block"
                  :data-key="'B-' + hit.paper_id + '-' + hit.block_id"
                  :data-label="hitTitle(hit)"
                >
                  <small>{{ hitTitle(hit) }} · {{ hit.block_id }}</small>
                  <p>{{ hit.text }}</p>
                  <a
                    v-if="hit.page && state.readings?.[hit.paper_id]?.level === 'fulltext'"
                    :href="pdfUrl(hit.paper_id, hit.page)"
                    class="text-button"
                    target="_blank"
                    rel="noopener"
                    ><FileText :size="14" /> 原文第 {{ hit.page }} 页</a
                  >
                  <button
                    class="text-button"
                    @click="
                      chat?.focusOn('block', 'B-' + hit.paper_id + '-' + hit.block_id, hitTitle(hit))
                    "
                  >
                    问这段原文
                  </button>
                </div>
                <div
                  v-for="(e, i) in state.evidence"
                  data-material="evidence"
                  :data-key="e.id"
                  :data-label="e.claim"
                  :id="e.id"
                  :key="e.id"
                  :class="['evidence-card', { selected: selectedEvidence === e.id }]"
                >
                  <div class="evidence-head">
                    <span
                      >证据 {{ Number(i) + 1 }} ·
                      {{ state.papers?.find((p: Data) => p.id === e.paper_id)?.title }}</span
                    ><small>{{ e.dimension }} · {{ e.page ? `第 ${e.page} 页` : "摘要" }}</small>
                  </div>
                  <h4>{{ e.claim }}</h4>
                  <blockquote>{{ e.quote }}</blockquote>
                  <footer>
                    <a
                      v-if="e.page && state.readings?.[e.paper_id]?.level === 'fulltext'"
                      :href="pdfUrl(e.paper_id, e.page)"
                      class="text-button"
                      target="_blank"
                      rel="noopener"
                      ><FileText :size="14" /> 原文第 {{ e.page }} 页</a
                    >
                    <span v-else>语义支持待核验</span>
                    <button class="text-button" @click="chat?.focusOn('evidence', e.id, e.claim)">
                      问这条证据
                    </button>
                  </footer>
                </div>
                <p v-if="!state.evidence?.length" class="muted">
                  证据抽取完成后将出现在这里。
                </p></template
              >
              <template v-if="tab === 'process'">
                <ExecutionTrace :task="current" :events="events" @navigate="navigateArtifact" />
                <details
                  v-if="runWarnings.length || readingCoverage.length || state.diagnostics?.length"
                  class="raw-events run-notes"
                >
                  <summary>检索与核验记录</summary>
                  <ul v-if="readingCoverage.length" class="reading-coverage">
                    <li v-for="item in readingCoverage" :key="item.id">
                      文献 {{ String(item.number).padStart(2, "0") }} · {{ item.read }} / {{ item.total }} 块
                    </li>
                  </ul>
                  <ul v-if="runWarnings.length">
                    <li v-for="warning in runWarnings" :key="warning">{{ warning }}</li>
                  </ul>
                  <ul v-if="state.diagnostics?.length">
                    <li v-for="(note, index) in state.diagnostics" :key="index">
                      {{ note.source }} · {{ note.status }} · {{ note.count ?? 0 }} 条
                      <span v-if="note.query"> · {{ note.query }}</span>
                    </li>
                  </ul>
                </details>
                <details class="raw-events">
                  <summary>
                    完整运行记录<span v-if="totals.calls"> · {{ totals.calls }} 次调用 · {{ totals.tokens.toLocaleString() }} tokens</span>
                  </summary>
                  <div v-if="state.plan" class="plan-box">
                    <b>检索计划</b>
                    <p v-for="query in state.plan.queries">{{ query }}</p>
                    <small>子主题：{{ state.plan.subtopics.join(" / ") }}</small>
                    <div class="plan-dimensions">
                      <span v-for="dimension in state.plan.dimensions" :key="dimension">{{
                        dimension
                      }}</span>
                    </div>
                  </div>
                  <div class="usage-table" v-if="totals.calls">
                    <div v-for="(meter, stage) in state.usage">
                      <b>{{ stages.find((s) => s.id === String(stage))?.name || stage }}</b
                      ><span>{{ meter.calls }} 次调用</span
                      ><span>{{ meter.input_tokens }} 输入 / {{ meter.output_tokens }} 输出 tokens</span
                      ><span v-if="meter.unknown_usage_calls"
                        >{{ meter.unknown_usage_calls }} 次用量未返回</span
                      >
                    </div>
                  </div>
                  <div class="timeline">
                    <div v-for="event in events" :key="event.id" class="event">
                      <i :class="event.kind"></i
                      ><time>{{ new Date(event.at).toLocaleTimeString("zh-CN") }}</time
                      ><span>{{ event.message }}</span
                      ><small>{{ event.stage }}</small>
                      <details
                        v-if="event.detail && Object.keys(event.detail).length"
                        class="event-detail"
                      >
                        <summary>查看阶段详情</summary>
                        <pre>{{ JSON.stringify(event.detail, null, 2) }}</pre>
                      </details>
                    </div>
                  </div>
                </details></template
              >
            </div>
          </div>
        </div>
        <div v-if="chatOpen" class="scrim chat-scrim" @click="chatOpen = false"></div>
        <ChatPane
          ref="chat"
          :key="current.id"
          :session-id="current.session_id"
          :task-id="current.id"
          :view="reading"
          :panel-open="chatOpen"
          :hidden-panel="hideChat"
          :selected-text="selectedText"
          @open="openChat"
          @activity="refreshList().catch(() => {})"
          @close="chatOpen = false"
          @locate="showTarget"
          @clear-selection="selectedText = ''"
          @cite="chatCitation"
        />
      </section>
    </main>
  </div>
</template>

<style scoped>
.run-notes ul { margin: 4px 0 12px; padding-left: 20px; font-size: 13px; line-height: 1.7; overflow-wrap: anywhere; }
.run-notes li + li { margin-top: 5px; }
.skipped-papers { padding: 16px 0; font-size: 14px; }
.skipped-papers summary { cursor: pointer; font-weight: 600; }
.skipped-papers article { padding: 14px 0; line-height: 1.6; }
.skipped-papers p { margin: 4px 0 0; color: var(--muted); }
.draft-saving {
  font-size: 13px;
  color: var(--muted);
}
.draft-failure {
  flex-wrap: wrap;
  gap: 8px;
}
.draft-failure button {
  font-size: 13px;
  text-decoration: underline;
}
@media (max-width: 460px) {
  .draft-saving {
    display: none;
  }
}
.options:has(.period) {
  align-items: start;
}
@container (max-width:640px) {
  .options:has(.period) {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
  }
  .options:has(.period) > :is(.period, .advanced-toggle) {
    grid-area: 1 / 1;
  }
  .options:has(.period) .advanced-toggle {
    justify-self: end;
    margin-top: -3px;
  }
}
</style>
