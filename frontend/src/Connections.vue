<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import {
  ArrowLeft,
  Plus,
  Check,
  Database,
  Workflow,
  Server,
  Trash2,
  RefreshCw,
  LoaderCircle,
  Search,
  Plug,
  X,
} from "lucide-vue-next";

type Provider = {
  name: string;
  backend: string;
  base_url: string;
  api_key: string;
  model: string;
  json_mode: boolean;
  max_output_tokens: number;
  timeout: number;
  thinking: string;
};
type Settings = {
  providers: Record<string, Provider>;
  agents: Record<string, string>;
  fallbacks: Record<string, string>;
  openalex_key: string;
  semantic_scholar_key: string;
  web_search_enabled: boolean;
  web_search_provider: string;
  embedding_provider: string;
  embedding_model: string;
};
const emit = defineEmits(["close"]);
const config = ref<Settings>(),
  saved = ref(""),
  selected = ref(""),
  section = ref("model");
const pending = ref(""),
  error = ref(""),
  message = ref("");
const choices = ref<string[]>([]),
  query = ref(""),
  showList = ref(false);
const provider = computed(() => config.value?.providers[selected.value]);
const dirty = computed(() => !!config.value && JSON.stringify(config.value) !== saved.value);
const filtered = computed(() =>
  choices.value.filter((id) => id.toLowerCase().includes(query.value.trim().toLowerCase())),
);
const stages = [
  { id: "chat", name: "右侧对话" },
  { id: "search", name: "文献检索" },
  { id: "read", name: "渐进阅读" },
  { id: "analyse", name: "综合分析" },
  { id: "outline", name: "章节大纲" },
  { id: "write", name: "证据写作" },
];
const usedBy = computed(() =>
  stages.filter((s) => (config.value?.agents[s.id] || config.value?.agents.analyse) === selected.value),
);
const selectable = computed(() => Object.entries(config.value?.providers || {}));
const selectedSearch = computed({
  get: () =>
    config.value?.web_search_enabled === false ? "disabled" : config.value?.web_search_provider || "",
  set: (value: string) => {
    if (!config.value) return;
    config.value.web_search_enabled = value !== "disabled";
    config.value.web_search_provider = value === "disabled" ? "" : value;
  },
});
const searchServices = computed(() =>
  selectable.value.filter(([, p]) =>
    /^https:\/\/api\.deepseek\.com(?:\/anthropic)?(?:\/v1)?\/?$/.test(p.base_url),
  ),
);
const presets = [
  { name: "DeepSeek", backend: "openai_compat", base_url: "https://api.deepseek.com" },
  { name: "OpenAI", backend: "openai", base_url: "https://api.openai.com/v1" },
  { name: "Anthropic", backend: "anthropic", base_url: "https://api.anthropic.com/v1" },
  { name: "自定义", backend: "openai_compat", base_url: "" },
];
const adding = ref(false);
function resetFeedback() {
  error.value = "";
  message.value = "";
}
function clearList() {
  choices.value = [];
  query.value = "";
  showList.value = false;
}
watch(
  [
    selected,
    () => provider.value?.base_url,
    () => provider.value?.backend,
    () => provider.value?.api_key,
  ],
  clearList,
);
watch([section, selected, () => JSON.stringify(config.value)], resetFeedback, { flush: "sync" });
async function request(path: string, method = "GET", body?: Provider | Settings) {
  const response = await fetch("/api/settings" + path, {
    method,
    headers: { "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "服务配置无效");
  return data;
}
async function run(action: string, fn: () => Promise<void>) {
  if (pending.value) return;
  resetFeedback();
  pending.value = action;
  try {
    await fn();
  } catch (e) {
    error.value = e instanceof TypeError ? "工作台连接失败，请检查本地服务" : (e as Error).message;
  } finally {
    pending.value = "";
  }
}
function select(id: string) {
  adding.value = false;
  section.value = "model";
  selected.value = id;
}
function add(preset: (typeof presets)[number]) {
  if (!config.value) return;
  // 首次安装的空服务已被五个阶段引用，直接复用可保留原有分配。
  const first = config.value.providers.default;
  const unused =
    selectable.value.length === 1 && first && !first.api_key && !first.model && !dirty.value;
  const id = unused ? "default" : "provider-" + Date.now();
  config.value.providers[id] = {
    ...preset,
    api_key: "",
    model: "",
    json_mode: true,
    max_output_tokens: preset.base_url === "https://api.deepseek.com" ? 32768 : 8192,
    timeout: preset.base_url === "https://api.deepseek.com" ? 180 : 90,
    thinking: preset.base_url === "https://api.deepseek.com" ? "disabled" : "auto",
  };
  select(id);
}
function remove() {
  const c = config.value,
    id = selected.value;
  if (!c || selectable.value.length < 2) return;
  const replacement = selectable.value.find(([key]) => key !== id)![0];
  if (
    (usedBy.value.length ||
      Object.values(c.fallbacks).includes(id) ||
      c.embedding_provider === id ||
      c.web_search_provider === id) &&
    JSON.parse(saved.value).providers[id]
  ) {
    error.value = "此服务仍在使用，请检查模型分配、联网搜索和向量服务。";
    return;
  }
  if (!window.confirm("移除服务「" + c.providers[id].name + "」？保存后生效。")) return;
  for (const [stage, key] of Object.entries(c.agents)) if (key === id) c.agents[stage] = replacement;
  for (const [stage, key] of Object.entries(c.fallbacks)) if (key === id) delete c.fallbacks[stage];
  if (c.embedding_provider === id) c.embedding_provider = "";
  if (c.web_search_provider === id) c.web_search_provider = "";
  delete c.providers[id];
  select(replacement);
}
function assign(stage: string, id: string) {
  const c = config.value!;
  if (id) c.agents[stage] = id;
  else delete c.agents[stage];
  if (!id || c.fallbacks[stage] === id) delete c.fallbacks[stage];
}
function assignAll() {
  for (const s of stages) assign(s.id, selected.value);
}
function updateFallback(stage: string, id: string) {
  if (id) config.value!.fallbacks[stage] = id;
  else delete config.value!.fallbacks[stage];
}
function check(p: Provider, needModel: boolean) {
  let url: URL;
  try {
    url = new URL(p.base_url);
  } catch {
    throw new Error("请填写完整的 API 地址");
  }
  if (
    !["https:", "http:"].includes(url.protocol) ||
    url.search ||
    url.hash ||
    url.username ||
    url.password
  )
    throw new Error("请使用不含凭据和查询参数的 HTTP 或 HTTPS 地址");
  if (/\/(chat\/completions|messages|models)\/?$/.test(url.pathname))
    throw new Error("请填写 API 根地址，去掉末尾的具体接口路径");
  if (!p.name.trim()) throw new Error("请填写服务名称");
  if (needModel && !p.model.trim()) throw new Error("请为「" + p.name + "」选择或填写模型 ID");
}
function probe(action: "models" | "test") {
  run(action, async () => {
    const p = provider.value!;
    check(p, action === "test");
    if (action === "models") clearList();
    const start = performance.now();
    const result = await request("/" + action + "/" + encodeURIComponent(selected.value), "POST", p);
    if (action === "models") {
      choices.value = result.models;
      showList.value = true;
    } else {
      if (!result.ok) throw new Error("模型未通过结构化响应检查");
      message.value =
        p.model + " · 连接正常 · " + ((performance.now() - start) / 1000).toFixed(1) + " 秒";
    }
  });
}
function useModel(id: string) {
  provider.value!.model = id;
  showList.value = false;
  query.value = "";
}
function loadConfig(value: Settings) {
  config.value = value;
  saved.value = JSON.stringify(value);
}
function save() {
  run("save", async () => {
    const c = config.value!;
    for (const [id, p] of Object.entries(c.providers)) {
      try {
        check(p, true);
      } catch (e) {
        select(id);
        throw e;
      }
    }
    loadConfig(await request("", "PUT", c));
    message.value = "设置已保存";
  });
}
function preventLeaving() {
  return !!pending.value || (dirty.value && !window.confirm("有未保存的更改，放弃并离开？"));
}
defineExpose({ preventLeaving });
function unload(e: BeforeUnloadEvent) {
  if (dirty.value) {
    e.preventDefault();
    e.returnValue = "";
  }
}
onMounted(() => {
  window.addEventListener("beforeunload", unload);
  run("load", async () => {
    const value = await request("");
    loadConfig(value);
    select(value.agents.chat || value.agents.analyse);
  });
});
onUnmounted(() => window.removeEventListener("beforeunload", unload));
</script>
<template>
  <main class="preferences">
    <header class="prefs-header">
      <button class="plain" @click="!preventLeaving() && emit('close')" :disabled="!!pending">
        <ArrowLeft :size="17" />返回工作台
      </button>
      <span v-if="dirty">未保存</span>
      <button class="primary" :disabled="!!pending || !dirty" @click="save">
        <LoaderCircle v-if="pending === 'save'" class="spin" :size="16" /><Check
          v-else
          :size="16"
        />保存设置
      </button>
    </header>
    <p v-if="!config" role="status">{{ error || "读取设置中…" }}</p>
    <div class="prefs-body" v-else>
      <nav aria-label="设置分类">
        <h1>设置</h1>
        <button
          v-for="item in [
            { id: 'model', name: '模型服务', icon: Server },
            { id: 'agents', name: '模型分配', icon: Workflow },
            { id: 'sources', name: '文献与向量', icon: Database },
          ]"
          :key="item.id"
          :aria-current="section === item.id ? 'page' : undefined"
          @click="
            section = item.id;
            adding = false;
          "
          :disabled="!!pending"
        >
          <component :is="item.icon" :size="17" />{{ item.name }}
        </button>
      </nav>
      <section class="prefs-main">
        <div v-if="error" class="feedback error" role="alert">{{ error }}</div>
        <div v-if="message" class="feedback success" role="status">
          <Check :size="15" />{{ message }}
        </div>
        <fieldset :disabled="!!pending">
          <template v-if="section === 'model' && provider">
            <div class="prefs-line">
              <h2>模型服务</h2>
              <button class="secondary" @click="adding = !adding" :aria-expanded="adding">
                <Plus :size="16" />添加服务
              </button>
            </div>
            <div v-if="adding" class="preset-list">
              <button v-for="p in presets" :key="p.name" @click="add(p)">{{ p.name }}</button>
            </div>
            <div class="services" v-if="selectable.length > 1">
              <button
                v-for="[id, p] in selectable"
                :key="id"
                @click="select(id)"
                :aria-pressed="selected === id"
              >
                {{ p.name || "未命名" }}
              </button>
            </div>
            <div class="settings-grid connection-form" :key="selected">
              <label
                >服务名称<input v-model="provider.name" maxlength="80" placeholder="服务名称"
              /></label>
              <label
                >接口协议<select v-model="provider.backend">
                  <option value="openai_compat">OpenAI 兼容</option>
                  <option value="openai">OpenAI</option>
                  <option value="anthropic">Anthropic</option>
                  <option value="anthropic_compat">Anthropic 兼容</option>
                </select></label
              >
              <label class="full"
                >API 地址<input
                  v-model.trim="provider.base_url"
                  type="url"
                  autocomplete="off"
                  spellcheck="false"
                  placeholder="https://api.example.com/v1"
              /></label>
              <label class="full"
                >API Key <span class="key-state" v-if="provider.api_key === '********'">已保存</span>
                <input
                  type="password"
                  autocomplete="new-password"
                  spellcheck="false"
                  v-model.trim="provider.api_key"
                  @focus="($event.target as HTMLInputElement).select()"
                  placeholder="输入密钥"
                />
              </label>
              <div class="full">
                <label for="model-id">模型 ID</label>
                <div class="model-row">
                  <input
                    id="model-id"
                    autocomplete="off"
                    v-model.trim="provider.model"
                    placeholder="手动填写或从列表选择"
                    spellcheck="false"
                  />
                  <button class="secondary" @click="probe('models')">
                    <RefreshCw :class="{ spin: pending === 'models' }" :size="15" />{{
                      pending === "models" ? "获取中" : "获取模型"
                    }}
                  </button>
                </div>
                <button class="text-button" v-if="choices.length && !showList" @click="showList = true">
                  查看 {{ choices.length }} 个模型
                </button>
                <section v-if="showList" class="model-picker" aria-label="可选模型">
                  <div>
                    <Search :size="15" /><input
                      aria-label="筛选模型"
                      v-model="query"
                      placeholder="筛选模型"
                      @keydown.enter.prevent="filtered.length === 1 && useModel(filtered[0])"
                    />
                    <span>{{ filtered.length }} / {{ choices.length }}</span
                    ><button class="icon-button" aria-label="收起模型列表" @click="showList = false">
                      <X :size="16" />
                    </button>
                  </div>
                  <div class="model-list">
                    <button
                      v-for="id in filtered"
                      :key="id"
                      @click="useModel(id)"
                      :aria-pressed="provider.model === id"
                    >
                      {{ id }}<Check v-if="provider.model === id" :size="16" />
                    </button>
                    <p v-if="!filtered.length">没有匹配的模型</p>
                  </div>
                </section>
              </div>
            </div>
            <div class="prefs-line check-model">
              <button
                class="secondary"
                @click="probe('test')"
                :disabled="!provider.model"
                title="发起结构化模型请求，可能产生费用"
              >
                <LoaderCircle v-if="pending === 'test'" class="spin" :size="15" /><Plug
                  v-else
                  :size="16"
                />{{ pending === "test" ? "测试中…" : "测试连接" }}
              </button>
              <button v-if="selectable.length > 1" class="plain remove" @click="remove">
                <Trash2 :size="15" />移除服务
              </button>
            </div>
            <details class="prefs-advanced">
              <summary>生成参数</summary>
              <div class="settings-grid">
                <label
                  >最大输出 tokens<input
                    type="number"
                    min="256"
                    max="65536"
                    v-model.number="provider.max_output_tokens"
                /></label>
                <label
                  >超时秒数<input type="number" min="5" max="180" v-model.number="provider.timeout"
                /></label>
                <template v-if="!provider.backend.startsWith('anthropic')">
                  <label
                    >思考模式<select v-model="provider.thinking">
                      <option value="auto">服务默认</option>
                      <option value="disabled">关闭</option>
                      <option value="enabled">开启</option>
                    </select></label
                  >
                  <label class="check-label"
                    ><input type="checkbox" v-model="provider.json_mode" />JSON 输出模式</label
                  >
                </template>
              </div>
            </details>
            <div class="prefs-line usage-row">
              <button class="text-button" @click="section = 'agents'">
                {{ usedBy.length ? "已分配给 " + usedBy.length + " 个环节" : "尚未分配" }}
              </button>
              <button class="plain" v-if="usedBy.length < stages.length" @click="assignAll">
                用于全部环节
              </button>
            </div>
          </template>
          <template v-if="section === 'agents'">
            <h2>模型分配</h2>
            <div class="routing labels">
              <span>使用位置</span><span>主服务</span><span>备用服务</span>
            </div>
            <div class="routing" v-for="stage in stages" :key="stage.id">
              <b>{{ stage.name }}</b>
              <select
                :aria-label="stage.name + '主服务'"
                :value="config.agents[stage.id] || ''"
                @change="assign(stage.id, ($event.target as HTMLSelectElement).value)"
              >
                <option v-if="stage.id === 'chat'" value="">跟随综合分析</option>
                <option v-for="[id, p] in selectable" :key="id" :value="id">
                  {{ p.name }} · {{ p.model }}
                </option>
              </select>
              <select
                :aria-label="stage.name + '备用服务'"
                :disabled="!config.agents[stage.id]"
                :value="config.fallbacks[stage.id] || ''"
                @change="updateFallback(stage.id, ($event.target as HTMLSelectElement).value)"
              >
                <option value="">{{ config.agents[stage.id] ? "不使用" : "跟随综合分析" }}</option>
                <option
                  v-for="[id, p] in selectable"
                  :key="id"
                  :disabled="config.agents[stage.id] === id"
                  :value="id"
                >
                  {{ p.name }} · {{ p.model }}
                </option>
              </select>
            </div>
          </template>
          <template v-else-if="section === 'sources'">
            <h2>文献与向量</h2>
            <div class="settings-grid">
              <label class="full">
                选题与文献联网搜索
                <select v-model="selectedSearch" aria-label="选题与文献联网搜索">
                  <option value="">自动使用可用的 DeepSeek 服务</option>
                  <option value="disabled">不使用网页搜索</option>
                  <option v-for="[id, p] in searchServices" :key="id" :value="id">
                    {{ p.name }} · DeepSeek Search
                  </option>
                </select>
              </label>
              <button v-if="!searchServices.length" class="text-button full" @click="add(presets[0])">
                <Plus :size="15" />添加 DeepSeek 服务
              </button>
              <label class="full"
                >OpenAlex API Key<input
                  type="password"
                  autocomplete="new-password"
                  v-model.trim="config.openalex_key"
                  placeholder="选填"
              /></label>
              <label class="full"
                >Semantic Scholar API Key<input
                  type="password"
                  autocomplete="new-password"
                  v-model.trim="config.semantic_scholar_key"
                  placeholder="选填"
              /></label>
              <label
                >向量服务<select v-model="config.embedding_provider">
                  <option value="">本地词项向量</option>
                  <option v-for="[id, p] in selectable" :key="id" :value="id">{{ p.name }}</option>
                </select></label
              >
              <label
                >Embedding 模型<input
                  v-model.trim="config.embedding_model"
                  :disabled="!config.embedding_provider"
                  placeholder="模型 ID"
              /></label>
            </div>
          </template>
        </fieldset>
      </section>
    </div>
  </main>
</template>
