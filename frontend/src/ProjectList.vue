<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, shallowRef, watch } from "vue";
import {
  Check,
  ChevronLeft,
  Ellipsis,
  FilePenLine,
  FileText,
  FolderClock,
  RotateCcw,
  Search,
  Trash2,
  X,
} from "lucide-vue-next";
import ProjectMenu from "./ProjectMenu.vue";
import type { Project } from "./useProjects";

const props = defineProps<{ items: Project[]; active: string; trash: boolean; busy: boolean }>();
const emit = defineEmits<{
  open: [item: Project];
  rename: [id: string, title: string];
  remove: [item: Project];
  restore: [item: Project];
  toggleTrash: [];
}>();
const query = ref("");
const menu = ref("");
const trigger = shallowRef<HTMLButtonElement>();
const menuItem = computed(() => props.items.find((item) => item.id === menu.value));
const editing = ref("");
const title = ref("");
const search = ref<HTMLInputElement | null>(null);

function stamp(item: Project) {
  return props.trash ? item.deleted_at || item.updated : item.updated;
}
function dayNumber(d: Date) {
  return Date.UTC(d.getFullYear(), d.getMonth(), d.getDate()) / 86400000;
}
function groupLabel(value: string, now: Date) {
  const date = new Date(value);
  const days = dayNumber(now) - dayNumber(date);
  if (!Number.isFinite(days)) return "更早";
  if (days <= 0) return "今天";
  if (days === 1) return "昨天";
  if (days < 7) return "近 7 天";
  return (
    (date.getFullYear() === now.getFullYear() ? "" : date.getFullYear() + " 年 ") +
    (date.getMonth() + 1) +
    " 月"
  );
}
const today = ref(new Date());
let dateTimer: ReturnType<typeof setInterval>;
onMounted(() => {
  dateTimer = setInterval(() => {
    const now = new Date();
    if (now.toDateString() !== today.value.toDateString()) today.value = now;
  }, 30000);
});
onUnmounted(() => clearInterval(dateTimer));
function projectTooltip(item: Project) {
  const local = (stamp: string) => new Date(stamp).toLocaleString("zh-CN", { hour12: false });
  const times = [displayName(item), "创建于 " + local(item.created), "更新于 " + local(item.updated)];
  if (item.deleted_at) times.push("移入回收站 " + local(item.deleted_at));
  return times.join("\n");
}
const groups = computed(() => {
  const result = new Map<string, Project[]>();
  const term = query.value.trim().toLowerCase();
  const now = today.value;
  const rows = props.items.filter((item) => displayName(item).toLowerCase().includes(term));
  rows.sort((a, b) => Date.parse(stamp(b)) - Date.parse(stamp(a)));
  for (const row of rows) {
    const label = groupLabel(stamp(row), now);
    if (!result.has(label)) result.set(label, []);
    result.get(label)!.push(row);
  }
  return [...result.entries()];
});
const activeRun = (item: Project) => ["queued", "running", "cancelling"].includes(item.status);
const displayName = (item: Project) => item.title || "未命名调研";
function cancel() {
  closeMenu();
  editing.value = "";
}
function edit(item: Project) {
  closeMenu();
  editing.value = item.id;
  title.value = displayName(item);
  nextTick(() => (document.getElementById("edit-project-title") as HTMLInputElement | null)?.select());
}
function rename(id: string) {
  if (!title.value.trim()) return;
  emit("rename", id, title.value.trim());
  cancel();
}
function openMenu(event: MouseEvent | KeyboardEvent, item: Project) {
  if (menu.value === item.id && event.type === "click") {
    closeMenu();
    return;
  }
  trigger.value = event.currentTarget as HTMLButtonElement;
  menu.value = item.id;
}
function closeMenu() {
  menu.value = "";
  trigger.value = undefined;
}
function remove(item: Project) {
  closeMenu();
  emit("remove", item);
}
watch(() => props.active, closeMenu);
watch(
  () => props.trash,
  () => {
    query.value = "";
    cancel();
  },
);
watch(query, cancel);
</script>

<template>
  <label class="history-search">
    <Search :size="16" />
    <input
      ref="search"
      v-model="query"
      :aria-label="trash ? '搜索回收站' : '搜索项目'"
      :placeholder="trash ? '搜索回收站' : '搜索项目'"
    />
    <button
      v-if="query"
      class="icon-button clear-query"
      aria-label="清空搜索"
      @click="
        query = '';
        search?.focus();
      "
    >
      <X :size="14" />
    </button>
  </label>
  <div class="projects-heading">
    <button
      v-if="trash"
      class="icon-button"
      :disabled="busy"
      aria-label="返回项目列表"
      title="返回项目"
      @click="emit('toggleTrash')"
    >
      <ChevronLeft :size="16" />
    </button>
    <strong>{{ trash ? "回收站" : "项目" }}</strong>
    <button
      v-if="!trash"
      class="icon-button"
      :disabled="busy"
      aria-label="回收站"
      title="回收站"
      @click="emit('toggleTrash')"
    >
      <Trash2 :size="15" />
    </button>
  </div>
  <nav class="history" :aria-label="trash ? '回收站' : '项目列表'" @keydown.esc.stop="cancel" @scroll.passive="closeMenu">
    <section v-for="[label, rows] in groups" :key="label">
      <h3>{{ label }}</h3>
      <div
        v-for="item in rows"
        :key="item.id"
        class="project-row"
        :class="{ selected: !trash && active === item.id, 'menu-opened': menu === item.id }"
      >
        <form class="project-edit" v-if="editing === item.id" @submit.prevent="rename(item.id)">
          <input
            id="edit-project-title"
            v-model="title"
            aria-label="项目名称"
            maxlength="160"
            required
            @keydown.esc.stop="cancel"
          />
          <button class="icon-button" aria-label="保存项目名称" :disabled="busy || !title.trim()">
            <Check :size="15" />
          </button>
          <button type="button" class="icon-button" aria-label="取消重命名" @click="cancel">
            <X :size="15" />
          </button>
        </form>
        <template v-else>
          <button
            v-if="!trash"
            class="history-item"
            :disabled="busy"
            :title="projectTooltip(item)"
            :aria-current="active === item.id ? 'page' : undefined"
            @click="
              cancel();
              emit('open', item);
            "
          >
            <FolderClock v-if="activeRun(item)" :size="15" aria-label="调研中" />
            <FilePenLine v-else-if="item.status === 'draft'" :size="15" aria-label="草稿" />
            <FileText v-else :size="15" />
            <span>{{ displayName(item) }}</span>
          </button>
          <div class="trashed" v-else :title="projectTooltip(item)">
            <FileText :size="15" /><span>{{ displayName(item) }}</span>
          </div>
          <button
            v-if="trash"
            class="icon-button"
            :aria-label="'恢复 ' + displayName(item)"
            title="恢复项目"
            :disabled="busy"
            @click="emit('restore', item)"
          >
            <RotateCcw :size="15" />
          </button>
          <button
            v-else
            class="icon-button project-more"
            :aria-label="'项目操作 ' + displayName(item)"
            :aria-expanded="menu === item.id"
            aria-haspopup="menu"
            :aria-controls="menu === item.id ? 'project-menu' : undefined"
            :disabled="busy"
            @click="openMenu($event, item)"
            @keydown.down.prevent="openMenu($event, item)"
          >
            <Ellipsis :size="17" />
          </button>
        </template>
      </div>
    </section>
    <p v-if="!groups.length" class="muted">
      {{ query ? "未找到匹配项目" : trash ? "回收站为空" : "暂无项目" }}
    </p>
  </nav>
  <ProjectMenu
    v-if="menuItem && trigger && !trash"
    :key="menuItem.id"
    :item="menuItem"
    :trigger="trigger"
    :busy="busy"
    :running="activeRun(menuItem)"
    @dismiss="closeMenu"
    @edit="edit"
    @remove="remove"
  />
</template>

<style scoped>
.history-search input:not([type]) {
  padding-right: 30px;
}
.history-search .clear-query {
  position: absolute;
  right: 2px;
  min-width: 30px;
}
.history-search .clear-query svg {
  position: static;
}
.projects-heading,
.project-row,
.project-edit,
.trashed {
  display: flex;
  align-items: center;
}
.projects-heading {
  margin: 10px 0 0;
  min-height: 34px;
  gap: 4px;
}
.projects-heading strong {
  font-weight: 600;
  font-size: 14px;
}
.projects-heading strong:first-child {
  padding-left: 10px;
  margin-right: auto;
}
.history h3 {
  font-size: 12px;
  color: var(--muted);
  font-weight: 500;
  margin: 14px 10px 5px;
}
.history section:first-child h3 {
  margin-top: 5px;
}
.project-row {
  border-radius: 9px;
  flex-wrap: wrap;
  margin: 1px 0;
  padding-right: 3px;
}
.project-row:hover,
.project-row:focus-within {
  background: #ebecef;
}
.project-row.selected {
  background: #e5e6eb;
}
.project-row.selected .history-item {
  color: var(--ink);
  font-weight: 550;
}
.project-row .history-item,
.trashed {
  flex: 1;
  min-width: 0;
  margin: 0;
  padding-right: 2px;
  background: transparent;
}
.trashed {
  font-size: 13px;
  padding-left: 10px;
  gap: 9px;
  min-height: 42px;
}
.trashed span {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.project-row .icon-button {
  min-width: 30px;
}
.project-row .icon-button:hover {
  background: #00000009;
}
.project-row button:disabled {
  background: none;
}
.project-edit {
  width: 100%;
  gap: 1px;
}
.project-edit {
  padding: 3px;
}
.project-edit input {
  font-size: 13px;
  min-height: 32px;
  padding: 5px 7px;
}
.project-row.menu-opened:not(.selected) {
  background: #ebecef;
}
.project-row .project-more[aria-expanded="true"] {
  color: var(--ink);
  background: #00000009;
  border-radius: 50%;
  min-height: 30px;
}
@media (hover: hover) and (min-width: 1081px) {
  .project-row:not(:hover, :focus-within, .menu-opened) .project-more {
    opacity: 0;
  }
}
@media (max-width: 1080px) {
  .project-row .icon-button {
    min-width: 36px;
    min-height: 40px;
  }
}
</style>
