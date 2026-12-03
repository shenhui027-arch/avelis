// 看板文字卡片的轻量格式：只认几种行首标记，结果交给 React 渲染（不拼 HTML，不执行任何内容）。
//   # / ## / ###  标题        - 或 *  列表项        ---  分隔线        **文字**  加粗        空行分段
// 纯函数、不依赖其他模块，便于单测。

export type Inline = { text: string; strong: boolean };
export type Block =
  | { type: "heading"; level: 1 | 2 | 3; content: Inline[] }
  | { type: "paragraph"; content: Inline[] }
  | { type: "list"; items: Inline[][] }
  | { type: "divider" };

/** **加粗**：成对的星号之间加粗；落单的星号原样保留。 */
export function inlines(line: string): Inline[] {
  const out: Inline[] = [];
  const pattern = /\*\*(.+?)\*\*/g;
  let at = 0;
  for (const match of line.matchAll(pattern)) {
    const start = match.index ?? 0;
    if (start > at) out.push({ text: line.slice(at, start), strong: false });
    out.push({ text: match[1], strong: true });
    at = start + match[0].length;
  }
  if (at < line.length) out.push({ text: line.slice(at), strong: false });
  return out;
}

export function textBlocks(source: string): Block[] {
  const blocks: Block[] = [];
  let paragraph: string[] = [];
  let list: Inline[][] | null = null;
  const flush = () => {
    if (paragraph.length) blocks.push({ type: "paragraph", content: inlines(paragraph.join("\n")) });
    paragraph = [];
    if (list) blocks.push({ type: "list", items: list });
    list = null;
  };
  for (const raw of source.replace(/\r\n?/g, "\n").split("\n")) {
    const line = raw.trimEnd();
    const heading = /^(#{1,3})\s+(.+)$/.exec(line.trim());
    const item = /^\s*[-*]\s+(.+)$/.exec(line);
    if (!line.trim()) { flush(); continue; }
    if (/^\s*-{3,}\s*$/.test(line)) { flush(); blocks.push({ type: "divider" }); continue; }
    if (heading) {
      flush();
      blocks.push({ type: "heading", level: heading[1].length as 1 | 2 | 3, content: inlines(heading[2].trim()) });
      continue;
    }
    if (item) {
      if (paragraph.length) { blocks.push({ type: "paragraph", content: inlines(paragraph.join("\n")) }); paragraph = []; }
      (list ??= []).push(inlines(item[1]));
      continue;
    }
    if (list) { blocks.push({ type: "list", items: list }); list = null; }
    paragraph.push(line);
  }
  flush();
  return blocks;
}

/** 只有一个标题或一条分隔线的文字卡片当作版面元素（小节标题、分隔线），不画卡片边框。 */
export function bareBlock(source: string): Extract<Block, { type: "heading" | "divider" }> | null {
  const blocks = textBlocks(source);
  const only = blocks.length === 1 ? blocks[0] : null;
  return only && (only.type === "heading" || only.type === "divider") ? only : null;
}
