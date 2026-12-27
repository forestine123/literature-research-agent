export const sourceNames = {
  arxiv: "arXiv",
  openalex: "OpenAlex",
  semantic_scholar: "Semantic Scholar",
};
export type Source = keyof typeof sourceNames;
export const allSources = Object.keys(sourceNames) as Source[];
export const isSource = (value: string): value is Source => allSources.includes(value as Source);
export type DraftPdf = { id: string; name: string; size: number };
export const paperLimit = 15;
export const firstYear = 1900;
export const currentYear = () => new Date().getFullYear();

export function periodIssue(from: number, to: number, lastYear = currentYear()) {
  if (![from, to].every((year) => Number.isInteger(year) && year >= firstYear && year <= lastYear))
    return "请输入 " + firstYear + " 至 " + lastYear + " 之间的年份";
  return from > to ? "起始年份不能晚于结束年份" : "";
}

export function paperCountIssue(value: unknown, selectedFiles: number) {
  const available = paperLimit - selectedFiles;
  if (value === "" || value == null) return "请输入在线论文篇数";
  if (typeof value !== "number" || !Number.isInteger(value) || value < 1)
    return "在线论文篇数必须为正整数";
  if (value > available)
    return selectedFiles
      ? "已选 " +
          selectedFiles +
          " 篇 PDF，在线最多可填 " +
          available +
          " 篇，合计不超过 " +
          paperLimit +
          " 篇"
      : "在线最多可填 " + paperLimit + " 篇";
  return "";
}
