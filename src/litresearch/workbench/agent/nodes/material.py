"""为跨文献调用选择整条证据，完整原文与证据表始终留在检查点中。"""

import json
from collections import defaultdict
from itertools import zip_longest

from ..state import GraphState

# 按请求中序列化的字符数限制证据片段，给正文、提示词和输出预留空间。
# 调用次数和实际 token 花费仍由 ModelClient 根据项目设置独立限制。
EVIDENCE_CHARS = 48_000


def _alternate(groups):
    for row in zip_longest(*groups):
        yield from (item for item in row if item is not None)


def evidence_window(state: GraphState, required: set[str] | None = None) -> list[dict]:
    """先保留已绑定的 ID，再按论文和维度轮流选取。只裁减尚未引用的完整记录。"""
    items = state["evidence"]
    sizes = {e["id"]: len(json.dumps(e, ensure_ascii=False)) + 2 for e in items}
    if sum(sizes.values()) <= EVIDENCE_CHARS:
        return items

    # 旧版检查点可能已绑定超过窗口的原文。引用完整性优先，不改写旧章节。
    selected = set(required or ())
    remaining = EVIDENCE_CHARS - sum(sizes.get(eid, 0) for eid in selected)
    papers = defaultdict(lambda: defaultdict(list))
    for e in items:
        if e["id"] not in selected:
            papers[e.get("paper_id")][e.get("dimension")].append(e["id"])
    for eid in _alternate(_alternate(groups.values()) for groups in papers.values()):
        if sizes[eid] <= remaining:
            selected.add(eid)
            remaining -= sizes[eid]
    result = [e for e in items if e["id"] in selected]
    if not result:
        raise ValueError("单条证据过长，无法完整纳入综合分析，已保留原始证据。")
    note = "跨文献分析按论文和维度选用部分完整证据。所有已复核证据均保留在证据索引中。"
    if len(result) < len(items) and note not in state["warnings"]:
        state["warnings"].append(note)
    return result
