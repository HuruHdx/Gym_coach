import { Fragment, type ReactNode } from "react";

import { OL_RE, UL_RE } from "../lib/chatRichTextParse";

export { matchOrderedListItem, OL_RE } from "../lib/chatRichTextParse";

type Props = {
  text: string;
  className?: string;
};

type RichBlock =
  | { kind: "paragraph"; lines: string[] }
  | { kind: "ul"; items: string[] }
  | { kind: "ol"; items: string[] }
  | { kind: "table"; headers: string[]; rows: string[][] };

const TABLE_ROW_RE = /^\|.+\|$/;
const TABLE_SEP_RE = /^\|[\s:|-]+\|$/;

/** 行内 `**加粗**`；不成对的 `**` 直接剥掉，避免裸露崩版。 */
function renderInline(text: string, keyPrefix: string): ReactNode[] {
  const parts = text.split(/(\*\*[^*]+\*\*)/g).filter((p) => p.length > 0);
  return parts.map((part, idx) => {
    if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
      return (
        <strong
          key={`${keyPrefix}-b-${idx}`}
          className="font-semibold text-[var(--accent-text)]"
        >
          {part.slice(2, -2)}
        </strong>
      );
    }
    return <Fragment key={`${keyPrefix}-t-${idx}`}>{part.replace(/\*\*/g, "")}</Fragment>;
  });
}

function splitTableCells(line: string): string[] {
  const trimmed = line.trim().replace(/^\|/, "").replace(/\|$/, "");
  return trimmed.split("|").map((cell) => cell.trim());
}

function isTableSep(line: string): boolean {
  if (!TABLE_SEP_RE.test(line.trim())) return false;
  const cells = splitTableCells(line);
  return cells.length > 0 && cells.every((c) => /^:?-{3,}:?$/.test(c));
}

function parseBlocks(text: string): RichBlock[] {
  const normalized = text.replace(/\r\n/g, "\n").replace(/\r/g, "\n");
  const lines = normalized.split("\n");
  const blocks: RichBlock[] = [];
  let i = 0;

  while (i < lines.length) {
    // 跳过空行（段间分隔）
    if (!lines[i].trim()) {
      i += 1;
      continue;
    }

    // Markdown 表格：表头 + 分隔行
    if (
      TABLE_ROW_RE.test(lines[i].trim()) &&
      i + 1 < lines.length &&
      isTableSep(lines[i + 1])
    ) {
      const headers = splitTableCells(lines[i]);
      i += 2;
      const rows: string[][] = [];
      while (i < lines.length && TABLE_ROW_RE.test(lines[i].trim()) && !isTableSep(lines[i])) {
        rows.push(splitTableCells(lines[i]));
        i += 1;
      }
      blocks.push({ kind: "table", headers, rows });
      continue;
    }

    // 有序 / 无序列表（连续行）
    const olMatch = lines[i].match(OL_RE);
    const ulMatch = lines[i].match(UL_RE);
    if (olMatch || ulMatch) {
      const ordered = Boolean(olMatch);
      const items: string[] = [];
      while (i < lines.length) {
        const line = lines[i];
        if (!line.trim()) break;
        const m = ordered ? line.match(OL_RE) : line.match(UL_RE);
        if (!m) break;
        items.push(m[1]);
        i += 1;
      }
      blocks.push({ kind: ordered ? "ol" : "ul", items });
      continue;
    }

    // 普通段落：直到空行或特殊块
    const para: string[] = [];
    while (i < lines.length) {
      const line = lines[i];
      if (!line.trim()) break;
      if (TABLE_ROW_RE.test(line.trim()) && i + 1 < lines.length && isTableSep(lines[i + 1])) break;
      if (OL_RE.test(line) || UL_RE.test(line)) break;
      para.push(line);
      i += 1;
    }
    if (para.length) blocks.push({ kind: "paragraph", lines: para });
  }

  return blocks;
}

function Paragraph({ lines, blockKey }: { lines: string[]; blockKey: string }) {
  return (
    <p className="text-meta leading-[1.7] text-[rgb(var(--text-1-rgb)/0.86)]">
      {lines.map((line, idx) => (
        <Fragment key={`${blockKey}-l-${idx}`}>
          {idx > 0 ? <br /> : null}
          {renderInline(line, `${blockKey}-${idx}`)}
        </Fragment>
      ))}
    </p>
  );
}

/**
 * 教练气泡轻量 Markdown：分段换行、列表、行内重点高亮、极简表格。
 * 无第三方依赖，兼容纯文本与超长回复。
 */
export function ChatRichText({ text, className }: Props) {
  const blocks = parseBlocks(text || "");
  if (!blocks.length) {
    return (
      <p
        className={`text-meta leading-[1.7] text-[rgb(var(--text-1-rgb)/0.86)] ${className || ""}`.trim()}
      />
    );
  }

  return (
    <div className={`space-y-2.5 ${className || ""}`.trim()}>
      {blocks.map((block, bi) => {
        const key = `b-${bi}`;
        if (block.kind === "paragraph") {
          return <Paragraph key={key} lines={block.lines} blockKey={key} />;
        }
        if (block.kind === "ul") {
          return (
            <ul
              key={key}
              className="list-disc space-y-1.5 pl-4 text-meta leading-[1.7] text-[rgb(var(--text-1-rgb)/0.86)] marker:text-[rgb(var(--accent-text-rgb)/0.78)]"
            >
              {block.items.map((item, ii) => (
                <li key={`${key}-i-${ii}`}>{renderInline(item, `${key}-${ii}`)}</li>
              ))}
            </ul>
          );
        }
        if (block.kind === "ol") {
          return (
            <ol
              key={key}
              className="list-decimal space-y-1.5 pl-4 text-meta leading-[1.7] text-[rgb(var(--text-1-rgb)/0.86)] marker:font-semibold marker:text-[rgb(var(--accent-text-rgb)/0.88)]"
            >
              {block.items.map((item, ii) => (
                <li key={`${key}-i-${ii}`}>{renderInline(item, `${key}-${ii}`)}</li>
              ))}
            </ol>
          );
        }
        // table
        return (
          <div key={key} className="overflow-x-auto rounded-md border border-line">
            <table className="min-w-full border-collapse text-micro text-ink">
              <thead>
                <tr className="bg-elevated">
                  {block.headers.map((h, hi) => (
                    <th
                      key={`${key}-h-${hi}`}
                      className="border-b border-line px-2 py-1.5 text-left font-semibold whitespace-nowrap"
                    >
                      {renderInline(h, `${key}-h-${hi}`)}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {block.rows.map((row, ri) => (
                  <tr key={`${key}-r-${ri}`} className="border-b border-line last:border-b-0">
                    {row.map((cell, ci) => (
                      <td key={`${key}-c-${ri}-${ci}`} className="px-2 py-1.5 align-top whitespace-nowrap">
                        {renderInline(cell, `${key}-c-${ri}-${ci}`)}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        );
      })}
    </div>
  );
}
