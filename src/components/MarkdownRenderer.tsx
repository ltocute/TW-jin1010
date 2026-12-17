import React from "react";

interface MarkdownRendererProps {
  content: string;
}

type Block =
  | { type: "heading"; level: 1 | 2 | 3; text: string }
  | { type: "paragraph"; text: string }
  | { type: "list"; items: string[] }
  | { type: "blockquote"; text: string }
  | { type: "table"; headers: string[]; rows: string[][] };

function isTableDivider(line: string): boolean {
  const trimmed = line.trim();
  return /^\|?(\s*:?-{3,}:?\s*\|)+\s*:?-{3,}:?\s*\|?$/.test(trimmed);
}

function splitTableRow(line: string): string[] {
  const trimmed = line.trim().replace(/^\|/, "").replace(/\|$/, "");
  return trimmed.split("|").map((cell) => cell.trim());
}

function parseMarkdownBlocks(markdown: string): Block[] {
  const lines = markdown.replace(/\r\n/g, "\n").split("\n");
  const blocks: Block[] = [];
  let i = 0;

  while (i < lines.length) {
    const rawLine = lines[i];
    const line = rawLine.trim();

    if (!line) {
      i++;
      continue;
    }

    // Markdown Table (GFM Pipe Table)
    if (
      line.includes("|") &&
      i + 1 < lines.length &&
      isTableDivider(lines[i + 1])
    ) {
      const headers = splitTableRow(line);
      const rows: string[][] = [];
      i += 2;
      while (i < lines.length && lines[i].trim().includes("|")) {
        rows.push(splitTableRow(lines[i]));
        i++;
      }
      blocks.push({ type: "table", headers, rows });
      continue;
    }

    // Headings
    const headingMatch = /^(#{1,3})\s+(.+)$/.exec(line);
    if (headingMatch) {
      const level = headingMatch[1].length as 1 | 2 | 3;
      blocks.push({ type: "heading", level, text: headingMatch[2].trim() });
      i++;
      continue;
    }

    // Blockquote
    if (line.startsWith(">")) {
      const quoteLines: string[] = [];
      while (i < lines.length && lines[i].trim().startsWith(">")) {
        quoteLines.push(lines[i].trim().replace(/^>\s?/, ""));
        i++;
      }
      blocks.push({ type: "blockquote", text: quoteLines.join(" ") });
      continue;
    }

    // Unordered List
    if (/^[-*•]\s+/.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^[-*•]\s+/.test(lines[i].trim())) {
        items.push(lines[i].trim().replace(/^[-*•]\s+/, ""));
        i++;
      }
      blocks.push({ type: "list", items });
      continue;
    }

    // Paragraph
    const paragraphLines: string[] = [];
    while (
      i < lines.length &&
      lines[i].trim() !== "" &&
      !/^#{1,3}\s+/.test(lines[i].trim()) &&
      !/^[-*•]\s+/.test(lines[i].trim()) &&
      !lines[i].trim().startsWith(">") &&
      !(
        lines[i].trim().includes("|") &&
        i + 1 < lines.length &&
        isTableDivider(lines[i + 1])
      )
    ) {
      paragraphLines.push(lines[i].trim());
      i++;
    }
    if (paragraphLines.length > 0) {
      blocks.push({ type: "paragraph", text: paragraphLines.join(" ") });
    }
  }

  return blocks;
}

/** 渲染行內粗體 (**text**) 與行內程式碼 (`code`)，純 React 節點輸出確保零 XSS 風險 */
function renderInlineText(text: string): React.ReactNode {
  const parts = text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g);
  return parts.map((part, idx) => {
    if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
      return (
        <strong key={idx} className="font-bold text-[#0F172A]">
          {part.slice(2, -2)}
        </strong>
      );
    }
    if (part.startsWith("`") && part.endsWith("`") && part.length > 2) {
      return (
        <code
          key={idx}
          className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-xs font-semibold text-[#0F172A]"
        >
          {part.slice(1, -1)}
        </code>
      );
    }
    return <React.Fragment key={idx}>{part}</React.Fragment>;
  });
}

/**
 * 輕量語意化 Markdown 渲染器
 * 將 GFM 管線表格轉為標準 HTML <table>，強化 Google SEO 與 AI 搜尋引擎 (GEO) 結構化引用率
 */
export function MarkdownRenderer({ content }: MarkdownRendererProps) {
  const blocks = parseMarkdownBlocks(content);

  return (
    <div className="space-y-5 text-sm leading-7 text-slate-700 sm:text-[15px]">
      {blocks.map((block, index) => {
        if (block.type === "heading") {
          if (block.level === 1) {
            return (
              <h2
                key={index}
                className="border-b border-slate-200 pb-2 text-lg font-extrabold text-[#0F172A] sm:text-xl"
              >
                {renderInlineText(block.text)}
              </h2>
            );
          }
          if (block.level === 2) {
            return (
              <h2
                key={index}
                className="pt-2 text-base font-extrabold text-[#0F172A] sm:text-lg"
              >
                {renderInlineText(block.text)}
              </h2>
            );
          }
          return (
            <h3
              key={index}
              className="pt-1 text-sm font-bold text-[#0F172A] sm:text-base"
            >
              {renderInlineText(block.text)}
            </h3>
          );
        }

        if (block.type === "list") {
          return (
            <ul
              key={index}
              className="list-disc space-y-2 pl-5 text-slate-700 marker:text-slate-400"
            >
              {block.items.map((item, itemIdx) => (
                <li key={itemIdx}>{renderInlineText(item)}</li>
              ))}
            </ul>
          );
        }

        if (block.type === "blockquote") {
          return (
            <blockquote
              key={index}
              className="rounded-r-lg border-l-4 border-[#0F172A] bg-[#F8FAFC] px-4 py-3 text-xs leading-relaxed text-slate-700 sm:text-sm"
            >
              {renderInlineText(block.text)}
            </blockquote>
          );
        }

        if (block.type === "table") {
          return (
            <div
              key={index}
              className="overflow-x-auto rounded-xl border border-slate-200 bg-white shadow-2xs"
            >
              <table className="w-full border-collapse text-left text-xs sm:text-sm">
                <thead>
                  <tr className="border-b border-slate-200 bg-[#F8FAFC] font-bold text-[#0F172A]">
                    {block.headers.map((header, hIdx) => (
                      <th
                        key={hIdx}
                        className="px-3.5 py-2.5 whitespace-nowrap"
                      >
                        {renderInlineText(header)}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-200">
                  {block.rows.map((row, rIdx) => (
                    <tr
                      key={rIdx}
                      className="transition hover:bg-slate-50/70"
                    >
                      {row.map((cell, cIdx) => {
                        const isPositive = /^\+\d/.test(cell);
                        const isNegative = /^-\d/.test(cell);
                        return (
                          <td
                            key={cIdx}
                            className={`px-3.5 py-2.5 ${
                              isPositive
                                ? "font-mono font-bold text-[#DC2626] tabular-nums"
                                : isNegative
                                  ? "font-mono font-bold text-[#16A34A] tabular-nums"
                                  : "text-slate-700"
                            }`}
                          >
                            {renderInlineText(cell)}
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          );
        }

        return (
          <p key={index} className="leading-relaxed text-slate-700">
            {renderInlineText(block.text)}
          </p>
        );
      })}
    </div>
  );
}
