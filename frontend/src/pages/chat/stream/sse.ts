// 增量 SSE 字节流解析器（移植自 Picus sse.ts）：处理跨 chunk 的 UTF-8 多字节字符、跨 chunk 的 \r\n、多行 data 拼接与注释心跳。
export interface ParsedSseEvent {
  event: string;
  data: string;
  id?: string;
}

export function createByteSseParser(onEvent: (event: ParsedSseEvent) => void) {
  const decoder = new TextDecoder();
  let buffer = "";
  let heldCR = false;

  function dispatch(block: string) {
    let event = "message";
    let id: string | undefined;
    const data: string[] = [];
    for (const line of block.split("\n")) {
      if (line === "" || line.startsWith(":")) continue;
      const colon = line.indexOf(":");
      const field = colon === -1 ? line : line.slice(0, colon);
      let value = colon === -1 ? "" : line.slice(colon + 1);
      if (value.startsWith(" ")) value = value.slice(1);
      if (field === "event") event = value;
      else if (field === "id") id = value;
      else if (field === "data") data.push(value);
    }
    if (data.length > 0) {
      onEvent({ event, data: data.join("\n"), ...(id !== undefined ? { id } : {}) });
    }
  }

  function drain() {
    for (let boundary = buffer.indexOf("\n\n"); boundary !== -1; boundary = buffer.indexOf("\n\n")) {
      const block = buffer.slice(0, boundary);
      buffer = buffer.slice(boundary + 2);
      dispatch(block);
    }
  }

  return {
    push(chunk: Uint8Array) {
      let text = (heldCR ? "\r" : "") + decoder.decode(chunk, { stream: true });
      heldCR = text.endsWith("\r");
      if (heldCR) text = text.slice(0, -1);
      buffer += text.replace(/\r\n?/g, "\n");
      drain();
    },
    flush() {
      const tail = (heldCR ? "\r" : "") + decoder.decode();
      heldCR = false;
      buffer += tail.replace(/\r\n?/g, "\n");
      drain();
      if (buffer !== "") {
        dispatch(buffer);
        buffer = "";
      }
    },
  };
}
