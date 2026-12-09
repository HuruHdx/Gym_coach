/** 有序编号：`1. 热身` / `1、先热身`；不误伤小数如 `1.5kg`。 */
export const OL_RE = /^\d+(?:、\s*|\.\s+)(.*)$/;

export const UL_RE = /^[-•*]\s+(.*)$/;

/** 命中有序列表则返回正文，否则 null。 */
export function matchOrderedListItem(line: string): string | null {
  const m = line.match(OL_RE);
  return m ? m[1] : null;
}
