"""原文回定位、证据筛选与引用校验。这些规则不依赖模型或图运行时。"""

import re
import unicodedata

from ..schemas import Evidence


def validate_claims(claims, evidence_ids):
    allowed = set(evidence_ids)
    for claim in claims:
        missing = sorted(set(claim.evidence_ids) - allowed)
        if missing:
            raise ValueError(f"出现未知证据 ID {missing}；只能使用提供的证据，不能编造或推测编号")
        if re.search(r"\[\s*E-[a-zA-Z0-9-]+\s*\]", claim.text):
            raise ValueError("正文不得自行插入证据 ID 引用，引用由 evidence_ids 统一生成")


def validate_review(review, paragraph_count):
    if any(i >= paragraph_count for i in review.rejected_paragraphs):
        raise ValueError(f"审查段落下标必须小于 {paragraph_count}，不能引用不存在的段落")


def canonical(text):
    """只规范化排版：空白、断行连字符及 Unicode 连字；保留字符到原文的映射。"""
    chars, positions = [], []
    skipped = set()
    for match in re.finditer(r"(?<=\w)-[ \t]*\n\s*(?=\w)", text):
        skipped.update(range(match.start(), match.end()))
    for offset, char in enumerate(text):
        if offset in skipped or char == "\u00ad":
            continue
        for value in unicodedata.normalize("NFKC", char):
            if value.isspace():
                if chars and chars[-1] != " ":
                    chars.append(" ")
                    positions.append(offset)
            else:
                chars.append(value)
                positions.append(offset)
    return "".join(chars), positions


def original_quote(text, quote):
    if quote in text:
        return quote
    content, positions = canonical(text)
    needle = canonical(quote)[0].strip()
    start = content.find(needle)
    if start < 0 or not needle:
        return None
    return text[positions[start] : positions[start + len(needle) - 1] + 1]


def verified_findings(paper_id, blocks, findings, start=0):
    lookup = {b.id: b for b in blocks}
    accepted, rejected = [], []
    for finding in findings:
        block = lookup.get(finding.block_id)
        located = original_quote(block.text, finding.quote) if block else None
        if not located:
            rejected.append(f"{paper_id}/{finding.block_id} 原文片段无法定位，已排除")
            continue
        accepted.append(
            Evidence(
                **finding.model_copy(update={"quote": located}).model_dump(),
                id=f"E-{paper_id}-{start + len(accepted) + 1}",
                paper_id=paper_id,
                page=block.page,
            )
        )
    return accepted, rejected


def balanced_evidence(items, per_dimension=4):
    counts, seen, result = {}, set(), []
    for item in items:
        key = (item["dimension"], canonical(item["quote"])[0])
        if key in seen or counts.get(item["dimension"], 0) >= per_dimension:
            continue
        seen.add(key)
        counts[item["dimension"]] = counts.get(item["dimension"], 0) + 1
        result.append(item)
    return result[:20]


def audit_material(title, evidence, blocks):
    """同一原文块只发送一次；证据保留 block_id，语义复核材料不截断。"""
    return {
        "title": title,
        "evidence": evidence,
        "source_blocks": {e["block_id"]: blocks[e["block_id"]] for e in evidence},
    }
