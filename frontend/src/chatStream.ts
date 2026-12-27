import { ref } from "vue";

// 以空行切分完整事件。浏览器收到的网络分片可能正好截在汉字或 JSON 转义中间。
export function useChatStream(afterText: () => void) {
  const text = ref(""),
    phase = ref("正在回复");
  let frame = 0;
  function reset() {
    cancelAnimationFrame(frame);
    frame = 0;
    text.value = "";
    phase.value = "正在回复";
  }
  async function consume<T>(response: Response, signal: AbortSignal): Promise<T> {
    if (!response.body || !response.ok) throw new Error("对话连接失败");
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let pending = "",
      answer = "";
    function render() {
      frame = 0;
      if (signal.aborted) return;
      text.value = answer;
      afterText();
    }
    try {
      while (!signal.aborted) {
        const { done, value } = await reader.read();
        if (done || signal.aborted) break;
        pending += decoder.decode(value, { stream: true });
        pending = pending.replaceAll("\r\n", "\n");
        let end: number;
        while ((end = pending.indexOf("\n\n")) !== -1) {
          const lines = pending.slice(0, end).split("\n");
          pending = pending.slice(end + 2);
          const type = lines
            .find((l) => l.startsWith("event:"))
            ?.slice(6)
            .trim();
          if (!type) continue;
          const data = JSON.parse(
            lines
              .filter((l) => l.startsWith("data:"))
              .map((l) => l.slice(5))
              .join("\n"),
          );
          if (type === "failed") throw new Error(data);
          if (type === "done") {
            if (frame) {
              cancelAnimationFrame(frame);
              render();
            }
            return data as T;
          }
          if (type === "phase") phase.value = data;
          if (type === "delta" || type === "replace") {
            answer = type === "delta" ? answer + data : data;
            if (!frame) frame = requestAnimationFrame(render);
          }
        }
      }
      throw new Error("回复传输中断，请重试。");
    } finally {
      await reader.cancel().catch(() => {});
    }
  }
  return { text, phase, consume, reset };
}
