// Offline zero-network API shim for the standalone MCP App bundle.
// All server communication in MCP Apps goes through the host JSON-RPC postMessage bridge (tools/call).

export class ApiError extends Error {
  status: number;
  body: unknown;
  constructor(status: number, message: string, body?: unknown) {
    super(message);
    this.status = status;
    this.body = body;
  }
}

export function isMissingResource(error: unknown): boolean {
  return error instanceof ApiError && error.status === 404;
}

function blocked(): never {
  throw new ApiError(0, "Direct HTTP requests are disabled in MCP App sandbox");
}

export const api = {
  GET: blocked,
  POST: blocked,
  PUT: blocked,
  PATCH: blocked,
  DELETE: blocked,
};

export async function unwrap<T>(_promise: Promise<T>): Promise<T> {
  return blocked();
}

export type Schemas = Record<string, unknown>;
