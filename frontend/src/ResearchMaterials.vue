<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { CircleHelp, ExternalLink, FileText, FolderOpen, Plus, Upload, X } from "lucide-vue-next";
import { allSources, sourceNames, paperLimit, type DraftPdf, type Source } from "./researchFilters";

const sources = defineModel<Source[]>("sources", { required: true });
const selection = defineModel<string[]>("selection", { required: true });
const onlineLimit = defineModel<number | string>("onlineLimit", { required: true });
const props = defineProps<{
  uploads: DraftPdf[];
  progress: string;
  issue: string;
  countIssue: string;
  dragging: boolean;
  busy: boolean;
}>();
const emit = defineEmits<{ add: [files: File[]]; remove: [id: string] }>();
const fileInput = ref<HTMLInputElement | null>(null);
const previousSources = ref<Source[]>(allSources);
const previousSelection = ref<string[]>([]);
watch(
  sources,
  (values) => {
    if (values.length) previousSources.value = values;
  },
  { immediate: true },
);
watch(
  selection,
  (ids) => {
    if (ids.length) previousSelection.value = ids;
  },
  { immediate: true },
);
const remaining = computed(() => paperLimit - selection.value.length);
const hasFiles = computed(() => props.uploads.length > 0);
const mixed = computed(() => sources.value.length > 0 && selection.value.length > 0);
const selectedMode = computed(() =>
  mixed.value ? "mixed" : sources.value.length ? "online" : selection.value.length ? "local" : "",
);
const modes = { online: "仅在线", local: "仅 PDF", mixed: "混合" };
function chooseMode(mode: keyof typeof modes) {
  if (mode === selectedMode.value) return;
  const ids = props.uploads.map((file) => file.id);
  const last = ids.filter((id) => previousSelection.value.includes(id));
  const restore = last.length ? last : ids;
  const nextSources = sources.value.length ? sources.value : previousSources.value;
  sources.value = mode === "local" ? [] : [...nextSources];
  selection.value =
    mode === "online" ? [] : mode === "mixed" ? restore.slice(0, paperLimit - 1) : restore;
}
function onFilePick(event: Event) {
  const input = event.target as HTMLInputElement;
  emit("add", Array.from(input.files || []));
  input.value = "";
}
function formatSize(bytes: number) {
  if (bytes < 1024) return bytes + " B";
  if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + " KB";
  return (bytes / 1024 / 1024).toFixed(1) + " MB";
}
</script>

<template>
  <section class="materials" aria-labelledby="materials-title">
    <header>
      <h2 id="materials-title"><FolderOpen :size="17" />调研资料</h2>
      <div role="group" aria-label="资料来源" class="source-modes">
        <button
          v-for="(label, key) in modes"
          :key="key"
          type="button"
          :aria-pressed="selectedMode === key"
          :disabled="busy || (key !== 'online' && !hasFiles) || (key === 'mixed' && !remaining)"
          :title="key !== 'online' && !hasFiles ? '请先添加 PDF' : undefined"
          @click="chooseMode(key)"
        >
          {{ label }}
        </button>
      </div>
    </header>
    <div class="online" role="group" aria-label="在线学术来源">
      <label v-for="(name, key) in sourceNames" :key="key">
        <input type="checkbox" v-model="sources" :value="key" :disabled="busy || !remaining" />{{ name }}
      </label>
      <div v-if="sources.length" class="count-control">
        <label
          >在线最多
          <input
            type="number"
            inputmode="numeric"
            :min="1"
            :max="remaining"
            step="1"
            v-model.number="onlineLimit"
            aria-label="在线论文数量"
            :disabled="busy"
            :aria-invalid="!!countIssue"
            :aria-describedby="countIssue ? 'count-error' : 'count-help'"
            required
          />
          篇
        </label>
        <button
          type="button"
          class="icon-button count-info"
          aria-label="篇数上限说明"
          aria-describedby="count-help"
        >
          <CircleHelp :size="15" />
        </button>
        <span id="count-help" role="tooltip">
          最多填写 {{ paperLimit }} 篇，在线论文与所选 PDF 合计不超过 {{ paperLimit }} 篇。
          <template v-if="selection.length">当前在线最多可选 {{ remaining }} 篇。</template>
        </span>
      </div>
      <p v-if="countIssue" class="upload-issue count-error" role="alert" id="count-error">
        {{ countIssue }}
      </p>
    </div>
    <div class="file-row" v-if="hasFiles">
      <span role="status">
        {{ progress || "已选 " + selection.length + " / " + uploads.length + " 篇 PDF" }}
      </span>
      <button
        v-if="uploads.length < paperLimit"
        type="button"
        class="plain"
        title="单篇不超过 30 MB"
        :disabled="busy"
        @click="fileInput?.click()"
      >
        <Plus :size="16" />添加 PDF
      </button>
    </div>
    <input
      ref="fileInput"
      type="file"
      accept=".pdf,application/pdf"
      multiple
      @change="onFilePick"
      hidden
    />
    <button
      v-if="!hasFiles"
      class="pdf-drop"
      type="button"
      :disabled="busy"
      aria-label="添加 PDF"
      @click="fileInput?.click()"
    >
      <Upload :size="19" />
      <span v-if="dragging">松开以添加 PDF</span>
      <span v-else-if="progress" role="status">{{ progress }}</span>
      <template v-else>
        <span>拖入 PDF 或<span>点击添加</span></span>
        <span class="file-limit">最多 {{ paperLimit }} 篇 · 单篇 30 MB</span>
      </template>
    </button>
    <ul v-else class="pdf-list" aria-label="已添加的 PDF">
      <li v-for="file in uploads" :key="file.id">
        <label>
          <input
            type="checkbox"
            v-model="selection"
            :value="file.id"
            :aria-label="'选用 ' + file.name"
            :disabled="busy || (mixed && remaining === 1 && !selection.includes(file.id))"
          />
        </label>
        <a
          :href="'/api/uploads/' + file.id + '/pdf'"
          target="_blank"
          rel="noopener noreferrer"
          :aria-label="'预览 ' + file.name"
          :title="file.name"
        >
          <FileText :size="17" /><span>{{ file.name }}</span
          ><ExternalLink :size="13" />
        </a>
        <span>{{ formatSize(file.size) }}</span>
        <button
          type="button"
          class="icon-button"
          :aria-label="'移除 ' + file.name"
          title="从草稿移除"
          :disabled="busy"
          @click="emit('remove', file.id)"
        >
          <X :size="16" />
        </button>
      </li>
    </ul>
    <p v-if="issue" class="upload-issue" role="alert">{{ issue }}</p>
    <p v-else-if="!selectedMode" class="upload-issue" role="alert">请选择在线来源或 PDF</p>
    <p v-else-if="!remaining" class="source-limit" role="status">
      已选满 {{ paperLimit }} 篇，取消一篇即可加入在线来源。
    </p>
    <p
      v-else-if="mixed && remaining === 1 && uploads.length === paperLimit"
      class="source-limit"
      role="status"
    >
      混合调研需留出至少 1 篇在线论文。
    </p>
  </section>
</template>

<style scoped>
.source-modes,
.online,
.online label,
.file-row,
.pdf-list label {
  display: flex;
  align-items: center;
}
.source-modes {
  margin-left: auto;
  padding: 3px;
  gap: 2px;
  border-radius: 10px;
  background: var(--wash);
}
.source-modes button {
  padding: 0 13px;
  min-height: 32px;
  font-size: 13px;
}
.source-modes button:disabled {
  color: #858791;
  background: none;
}
.source-modes button:enabled:hover {
  color: var(--ink);
}
.source-modes [aria-pressed="true"] {
  color: var(--ink);
  background: white;
  font-weight: 550;
  box-shadow:
    0 1px 3px #1819231c,
    0 0 0 1px #1819230c;
}
.online {
  gap: 6px 22px;
  padding: 4px 0 14px;
  flex-wrap: wrap;
}
.online label,
.pdf-list label {
  gap: 7px;
  color: var(--ink);
  font-size: 13px;
  cursor: pointer;
  min-height: 38px;
}
.materials input[type="checkbox"] {
  width: 16px;
  height: 16px;
}
.count-control {
  position: relative;
  margin-left: auto;
  display: flex;
  align-items: center;
}
.count-control label {
  cursor: text;
}
.count-control input[type="number"] {
  width: 60px;
  min-height: 34px;
  padding: 5px 6px;
  text-align: center;
  appearance: textfield;
}
.count-control input::-webkit-inner-spin-button,
.count-control input::-webkit-outer-spin-button {
  appearance: none;
  margin: 0;
}
.count-control input[aria-invalid="true"] {
  border-color: var(--danger);
}
.count-info {
  min-width: 30px;
}
#count-help {
  position: absolute;
  visibility: hidden;
  z-index: 3;
  bottom: calc(100% + 6px);
  right: 0;
  width: min(240px, 70cqw);
  color: white;
  background: var(--ink);
  border-radius: 9px;
  padding: 9px 12px;
  font-size: 13px;
  line-height: 1.6;
  pointer-events: none;
}
.count-info:is(:hover, :focus) + #count-help {
  visibility: visible;
}
.count-error {
  width: 100%;
  text-align: right;
  margin: 0;
}
.file-row {
  margin-bottom: 6px;
  min-height: 34px;
  font-size: 13px;
  color: var(--muted);
}
.file-row button {
  margin-left: auto;
}
.pdf-drop {
  min-height: 92px;
}
.file-limit,
.source-limit {
  color: var(--muted);
  font-size: 13px;
}
.file-limit {
  border-left: 1px solid var(--border);
  padding-left: 12px;
}
.source-limit {
  margin-top: 10px;
}
.pdf-list label {
  padding: 0 4px;
}
@container (max-width:610px) {
  .online {
    gap: 6px 14px;
  }
  .count-control {
    width: 100%;
    margin-left: 0;
  }
  #count-help {
    left: 0;
    right: auto;
  }
  .count-error {
    text-align: left;
  }
}
@container (max-width:460px) {
  .source-modes button {
    padding: 0 8px;
  }
  .pdf-drop {
    flex-wrap: wrap;
    align-content: center;
    gap: 8px;
  }
  .file-limit {
    width: 100%;
    border: none;
    padding: 0;
  }
  .online {
    gap: 4px 10px;
  }
  .online label {
    gap: 5px;
  }
  .pdf-list a svg:first-child {
    display: none;
  }
}
@container (max-width:355px) {
  .source-modes button {
    font-size: 12px;
    padding: 0 6px;
  }
  .online {
    column-gap: 7px;
  }
  .online label {
    font-size: 12px;
  }
}
</style>
