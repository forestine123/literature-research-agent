import { onBeforeUnmount, onMounted, ref, shallowRef, watch } from "vue";

export type Project = {
  id: string;
  parent_id?: string | null;
  title: string;
  created: string;
  updated: string;
  deleted_at: string | null;
  latest_task_id: string | null;
  status: string;
  task_count: number;
  dirty: boolean;
  revision: number;
};
export type DraftDialogue = { turns: any[]; chatDraft: string; pendingQuestion?: string };
export type DraftState = DraftDialogue & { research: Record<string, any> };
export type ProjectData = Project & { state?: Partial<DraftState> };
type Api = (path: string, options?: RequestInit) => Promise<any>;

export function useProjects(api: Api, snapshot: () => DraftState, isDirty: () => boolean) {
  const projects = ref<Project[]>([]);
  const trash = ref<Project[]>([]);
  const trashOpen = ref(false);
  const draft = shallowRef<Project | null>(null);
  const saving = ref(false);
  const saveError = ref("");
  const conflict = ref(false);
  let listSequence = 0;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let activeSave: Promise<void> | null = null;
  let edited = 0;
  let saved = 0;
  let persisted = "";

  async function refreshList() {
    const sequence = ++listSequence;
    const [rows, deleted] = await Promise.all([
      api("/projects"),
      trashOpen.value ? api("/projects?trash=true") : Promise.resolve(null),
    ]);
    if (sequence !== listSequence) return;
    projects.value = rows.filter((project: Project) => !project.parent_id);
    if (deleted) trash.value = deleted.filter((project: Project) => !project.parent_id);
  }

  function upsert(project: ProjectData) {
    const { state, ...row } = project;
    // 追加版本用自己的 ID 保存对话，侧栏沿用父项目的唯一入口。
    if (row.parent_id) return row;
    for (const list of [projects, trash]) {
      list.value = list.value.filter((p) => p.id !== row.id);
    }
    (row.deleted_at ? trash : projects).value.unshift(row);
    return row;
  }

  function attach(project: ProjectData | null) {
    clearTimeout(timer);
    draft.value = project ? upsert(project) : null;
    persisted = project ? JSON.stringify(snapshot()) : "";
    edited = saved = 0;
    saveError.value = "";
    conflict.value = false;
    saving.value = false;
  }

  function failed(error: unknown) {
    const code = (error as { status?: number })?.status;
    conflict.value = code === 409 || code === 404;
    saveError.value =
      code === 404
        ? "该项目已不可用，本页的修改尚未保存。"
        : conflict.value
          ? "其他页面已更新此项目，本页的修改尚未保存。"
          : "草稿保存失败，请检查连接后重试。";
  }

  // 任何时刻只有一个请求写入当前草稿。写入期间的新修改沿用服务端返回的修订号。
  async function savePending() {
    while (draft.value && edited !== saved) {
      const version = edited;
      const current = draft.value;
      const state = snapshot();
      const text = JSON.stringify(state);
      if (text !== persisted) {
        const body = JSON.stringify({
          revision: current.revision,
          dirty: current.dirty || isDirty(),
          state,
        });
        const updated = await api("/projects/" + current.id + "/draft", {
          method: "PUT",
          body,
          // 浏览器仅允许小于 64 KiB 的请求在页面离开后继续发送。
          keepalive: new Blob([body]).size < 64 * 1024,
        });
        if (draft.value?.id !== current.id) return;
        draft.value = upsert(updated);
        persisted = text;
      }
      saved = version;
      saveError.value = "";
    }
  }

  async function flush() {
    clearTimeout(timer);
    if (conflict.value) throw new Error(saveError.value);
    if (!draft.value || saved === edited) return;
    if (!activeSave) {
      saving.value = true;
      activeSave = savePending()
        .catch((error) => {
          failed(error);
          throw error;
        })
        .finally(() => {
          activeSave = null;
          saving.value = false;
        });
    }
    await activeSave;
    if (saved !== edited) await flush();
  }

  function schedule() {
    if (!draft.value) return;
    edited++;
    clearTimeout(timer);
    if (!conflict.value) timer = setTimeout(saveSafely, 420);
  }
  function saveSafely() {
    void flush().catch(() => {});
  }
  function onVisibility() {
    if (document.hidden) saveSafely();
  }
  watch(snapshot, schedule, { deep: true, flush: "sync" });
  onMounted(() => {
    window.addEventListener("pagehide", saveSafely);
    document.addEventListener("visibilitychange", onVisibility);
  });
  onBeforeUnmount(() => {
    clearTimeout(timer);
    window.removeEventListener("pagehide", saveSafely);
    document.removeEventListener("visibilitychange", onVisibility);
    saveSafely();
  });

  return {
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
  };
}
