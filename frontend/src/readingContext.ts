import { computed, ref, watch, type Ref } from "vue";

// 与报告、证据索引和导出使用同一顺序，内部 ID 只用于跳转。
export function evidenceLabel(items: { id: string }[] | undefined, id: string) {
  const index = items?.findIndex((item) => item.id === id) ?? -1;
  return index >= 0 ? "证据 " + (index + 1) : "查看依据";
}

export type Scope = {
  kind: "report" | "section" | "paper" | "block" | "evidence" | "library" | "index" | "process";
  id: string;
  label: string;
  automatic?: boolean;
};

// 只传版本内可校验的定位。正文、题名和页码由服务端从任务快照重建。
export function useReadingContext(
  tab: Ref<string>,
  task: Ref<Record<string, any> | null>,
  titles: Ref<string[]>,
) {
  const visible = ref<Scope | null>(null);
  const reading = computed<Scope>(() => {
    const id = task.value?.id ?? "";
    if (visible.value) return visible.value;
    if (tab.value === "papers") return { kind: "library", id, label: "文献库" };
    if (tab.value === "evidence") return { kind: "index", id, label: "证据索引" };
    if (tab.value === "report" && titles.value.length) return { kind: "report", id, label: "调研报告" };
    return { kind: "process", id, label: "执行过程" };
  });
  watch([tab, () => task.value?.id], () => {
    visible.value = null;
  });
  function focusEvidence(node:HTMLElement) {
    locate(node);
    node.scrollIntoView({block:"center",behavior:"instant"});
    const panel=node.closest<HTMLElement>(".content-panel");
    // 列表两端无法滚到正中。跳过这次由定位触发的滚动，保留点中的对象。
    if (panel) skipPosition = {panel, y:panel.scrollTop};
  }
  let skipPosition:{panel:HTMLElement;y:number}|null=null;
  function trackReading(event: Event) {
    const panel = event.currentTarget as HTMLElement;
    const skip = skipPosition;
    skipPosition=null;
    if (skip?.panel===panel && skip.y===panel.scrollTop) return;
    const line = panel.getBoundingClientRect().top + (tab.value === "evidence" ? panel.clientHeight/2 : Math.min(140, panel.clientHeight * 0.3));
    if (tab.value === "report") {
      const heading = Array.from(panel.querySelectorAll(".report h2"))
        .reverse()
        .find((h) => h.getBoundingClientRect().top <= line);
      const title = heading?.textContent?.trim() || "";
      visible.value =
        panel.scrollTop > 20 && titles.value.includes(title)
          ? { kind: "section", id: title, label: title }
          : null;
    } else if (tab.value === "papers" || tab.value === "evidence") {
      const node = Array.from(panel.querySelectorAll<HTMLElement>("[data-material]")).find((n) => {
        const rect = n.getBoundingClientRect();
        return rect.top <= line && rect.bottom > line;
      });
      if (node) locate(node);
      else if (panel.scrollTop === 0) visible.value = null;
    }
  }
  function locate(node: HTMLElement) {
    const { material, key, label } = node.dataset;
    if (key && label && (material === "paper" || material === "evidence" || material === "block"))
      visible.value = { kind: material, id: key, label };
  }
  function pickReading(event: Event) {
    const node = (event.target as HTMLElement).closest<HTMLElement>("[data-material]");
    if (node) locate(node);
  }
  return { reading, trackReading, pickReading, focusEvidence };
}
