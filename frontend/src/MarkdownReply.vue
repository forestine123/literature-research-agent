<script setup lang="ts">
import { computed } from "vue";
import { Marked } from "marked";
import DOMPurify from "dompurify";

const props = defineProps<{ content: string; streaming?: boolean }>();
const parser = new Marked({
  gfm: true,
  breaks: true,
  renderer: {
    html({ text }) {
      return text.replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;");
    },
    image({ text }) {
      return text.replace(/[<>&]/g, "");
    },
  },
});
const html = computed(() => {
  const result = DOMPurify.sanitize(parser.parse(props.content, { async: false }), {
    ALLOWED_TAGS: [
      "p",
      "br",
      "strong",
      "em",
      "del",
      "hr",
      "a",
      "ul",
      "ol",
      "li",
      "code",
      "pre",
      "blockquote",
      "h1",
      "h2",
      "h3",
      "h4",
      "h5",
      "h6",
      "table",
      "thead",
      "tbody",
      "tr",
      "th",
      "td",
    ],
    ALLOWED_ATTR: ["href", "class", "align", "start"],
    ALLOW_DATA_ATTR: false,
    RETURN_DOM_FRAGMENT: true,
  });
  for (const a of Array.from(result.querySelectorAll("a"))) {
    const href = a.getAttribute("href") || "";
    let safe = false;
    try {
      const url = new URL(href);
      safe = ["http:", "https:"].includes(url.protocol) && !url.username && !url.password;
    } catch {
      /* 保留链接文字 */
    }
    if (!safe) {
      a.replaceWith(...Array.from(a.childNodes));
      continue;
    }
    a.target = "_blank";
    a.rel = "noopener noreferrer";
  }
  for (const code of Array.from(result.querySelectorAll("pre > code"))) {
    const pre = code.parentElement!;
    const panel = document.createElement("div"),
      bar = document.createElement("div"),
      button = document.createElement("button");
    panel.className = "md-code";
    bar.className = "md-code-tools";
    bar.textContent = code.className.replace(/^language-/, "").slice(0, 32) || "代码";
    button.type = "button";
    button.textContent = "复制代码";
    button.disabled = !!props.streaming;
    bar.appendChild(button);
    pre.replaceWith(panel);
    panel.append(bar, pre);
  }
  const fragment = document.createElement("div");
  fragment.append(result);
  return fragment.innerHTML;
});
async function copyCode(event: MouseEvent) {
  const button = (event.target as HTMLElement).closest<HTMLButtonElement>(".md-code-tools button");
  const code = button?.closest(".md-code")?.querySelector("code");
  if (!button || !code) return;
  try {
    await navigator.clipboard.writeText(code.textContent || "");
    button.textContent = "已复制";
  } catch {
    button.textContent = "请手动复制";
  }
  setTimeout(() => (button.textContent = "复制代码"), 1600);
}
</script>
<template>
  <div
    class="chat-prose markdown-reply"
    :class="{ streaming }"
    :aria-busy="!!streaming"
    v-html="html"
    @click="copyCode"
  ></div>
</template>
<style>
.markdown-reply {
  line-height: 1.8;
  min-width: 0;
  overflow-wrap: anywhere;
}
.markdown-reply :is(h1, h2, h3, h4, h5, h6) {
  font-size: 15px;
  letter-spacing: 0;
  line-height: 1.55;
  color: var(--ink);
  margin: 1em 0 0.5em;
}
.markdown-reply h1 {
  font-size: 18px;
}
.markdown-reply h2 {
  font-size: 16px;
}
.markdown-reply > :first-child {
  margin-top: 0;
}
.markdown-reply > :last-child,
.markdown-reply li > :last-child {
  margin-bottom: 0;
}
.markdown-reply a {
  color: #305d98;
  text-decoration: underline;
  text-underline-offset: 3px;
}
.markdown-reply hr {
  border: none;
  border-top: 1px solid var(--line);
  margin: 1em 0;
}
.markdown-reply table {
  margin: 0.65em 0 1em;
  max-width: 100%;
  scrollbar-width: thin;
  line-height: 1.6;
}
.markdown-reply :is(th, td) {
  min-width: 80px;
  padding: 7px 9px;
}
.markdown-reply :is(th, td)[align="right"] {
  text-align: right;
}
.markdown-reply :is(th, td)[align="center"] {
  text-align: center;
}
.markdown-reply li + li {
  margin-top: 0.26em;
}
.markdown-reply blockquote {
  margin: 0.75em 0;
  padding: 2px 0 2px 12px;
  border-left: 3px solid var(--line);
  color: var(--muted);
}
.markdown-reply blockquote :last-child {
  margin: 0;
}
.markdown-reply code {
  font:
    0.92em/1.68 Consolas,
    monospace;
  background: var(--wash);
  padding: 2px 4px;
  border-radius: 4px;
}
.md-code {
  background: var(--wash);
  border: 1px solid var(--line);
  border-radius: 9px;
  overflow: hidden;
  margin: 0.8em 0;
}
.markdown-reply .md-code pre {
  margin: 0;
  max-height: 420px;
  padding: 10px 13px;
  scrollbar-width: thin;
}
.markdown-reply .md-code code {
  display: block;
  white-space: pre;
  padding: 0;
  font-size: 13px;
}
.md-code-tools {
  display: flex;
  align-items: center;
  justify-content: space-between;
  color: var(--muted);
  font-size: 12px;
  line-height: 1.5;
  padding: 4px 12px;
  border-bottom: 1px solid var(--line);
}
.md-code-tools button {
  min-height: 26px;
  padding: 0;
  background: transparent;
  color: inherit;
  font-size: 12px;
}
.md-code-tools button:hover {
  color: var(--ink);
}
.markdown-reply.streaming > :last-child:is(p, ul, ol, h1, h2, h3)::after {
  content: "";
  display: inline-block;
  width: 6px;
  height: 1em;
  margin-left: 3px;
  vertical-align: -0.13em;
  background: currentColor;
  opacity: 0.6;
  border-radius: 2px;
}
</style>
