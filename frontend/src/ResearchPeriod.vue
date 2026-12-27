<script setup lang="ts">
import { computed, ref } from "vue";
import { CalendarDays } from "lucide-vue-next";
import { currentYear, firstYear, periodIssue } from "./researchFilters";

const props = defineProps<{ lastYear: number }>();
const start = defineModel<number | string>("start", { required: true });
const end = defineModel<number | string>("end", { required: true });
const presets = [1, 3, 5, 10];
const from = ref<HTMLInputElement | null>(null);
const custom = ref(false);
const issue = computed(() => periodIssue(start.value as number, end.value as number, props.lastYear));
const chosen = computed(() =>
  custom.value
    ? undefined
    : presets.find((n) => end.value === props.lastYear && start.value === end.value - n + 1),
);
function choose(n: number) {
  custom.value = false;
  const year = currentYear();
  start.value = year - n + 1;
  end.value = year;
}
function customize() {
  custom.value = true;
  from.value?.focus();
  from.value?.select();
}
</script>

<template>
  <div class="period">
    <div class="period-title"><CalendarDays :size="16" />发表年份</div>
    <div class="presets" role="group" aria-label="快捷年份">
      <button
        v-for="n in presets"
        :key="n"
        type="button"
        :aria-pressed="chosen === n"
        @click="choose(n)"
      >
        {{ n === 1 ? "今年" : "近 " + n + " 年" }}
      </button>
      <button type="button" :aria-pressed="!chosen" @click="customize">自定义</button>
    </div>
    <div class="year-range">
      <input
        ref="from"
        @blur="custom = false"
        aria-label="起始年份"
        v-model.number="start"
        type="number"
        inputmode="numeric"
        :min="firstYear"
        :max="lastYear"
        :aria-invalid="!!issue"
        :aria-describedby="issue ? 'year-issue' : undefined"
        required
      />
      <span aria-hidden="true">至</span>
      <input
        aria-label="结束年份"
        v-model.number="end"
        type="number"
        inputmode="numeric"
        :min="firstYear"
        :max="lastYear"
        :aria-invalid="!!issue"
        :aria-describedby="issue ? 'year-issue' : undefined"
        required
      />
      <span v-if="issue" role="alert" id="year-issue">{{ issue }}</span>
    </div>
  </div>
</template>

<style scoped>
.period {
  display: grid;
  grid-template-columns: max-content minmax(0, 1fr);
  gap: 9px 18px;
  align-items: center;
  min-width: 0;
}
.period-title,
.presets {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  color: var(--muted);
}
.presets {
  gap: 4px;
  flex-wrap: wrap;
}
.presets button {
  padding: 0 10px;
  min-height: 32px;
  font-size: 13px;
}
.presets button:hover {
  background: var(--wash);
}
.presets [aria-pressed="true"] {
  background: var(--soft);
  color: var(--ink);
  font-weight: 550;
}
.year-range {
  grid-column: 2;
  font-size: 13px;
}
.year-range input[aria-invalid="true"] {
  border-color: var(--danger);
}
[role="alert"] {
  color: var(--danger);
}
@container (max-width:720px) {
  .period {
    grid-template-columns: 1fr;
    gap: 8px;
  }
  .period-title {
    min-height: 28px;
  }
  .year-range {
    grid-column: 1;
  }
  .presets button {
    flex: 0 1 auto;
    min-height: 36px;
    padding-inline: clamp(5px, 2cqw, 10px);
  }
}
@container (max-width:400px) {
  .presets {
    justify-content: space-between;
    gap: 1px;
  }
  .presets button {
    padding-inline: 4px;
    font-size: 12px;
  }
}
</style>
