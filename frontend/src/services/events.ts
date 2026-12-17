// SSE 事件流：断线自动重连、按游标增量续传、前台/后台切换。
// 事件只做分发，刷新与提示由 store 注册的处理函数决定。

import type { ServerEvent } from "../types";

type EventHandler = (data: ServerEvent) => void;
type StateHandler = (online: boolean) => void;

const CURSOR_KEY = "courseark.lastEventId";

let stream: EventSource | null = null;
let lastEventId = 0;
let handlers: EventHandler[] = [];
let stateHandlers: StateHandler[] = [];
let online = false;

try {
  const saved = Number(sessionStorage.getItem(CURSOR_KEY));
  if (Number.isSafeInteger(saved) && saved > 0) lastEventId = saved;
} catch {
  lastEventId = 0;
}

function persistCursor() {
  try {
    sessionStorage.setItem(CURSOR_KEY, String(lastEventId));
  } catch {
    /* 存不下就只在本次内存里续传 */
  }
}

function emitState(value: boolean) {
  if (online === value) return;
  online = value;
  for (const handler of stateHandlers) handler(value);
}

export function currentLastEventId(): number {
  return lastEventId;
}

export function onServerEvent(handler: EventHandler): () => void {
  handlers = [...handlers, handler];
  return () => {
    handlers = handlers.filter((item) => item !== handler);
  };
}

export function onConnectionState(handler: StateHandler): () => void {
  stateHandlers = [...stateHandlers, handler];
  return () => {
    stateHandlers = stateHandlers.filter((item) => item !== handler);
  };
}

export function connectStream() {
  if (stream) return;
  const query = lastEventId > 0 ? "last_event_id=" + lastEventId : "tail=100";
  const connection = new EventSource("/api/events/stream?" + query);
  stream = connection;
  connection.onopen = () => {
    if (stream === connection) emitState(true);
  };
  connection.onerror = () => {
    if (stream === connection) emitState(false);
  };
  connection.onmessage = (message) => {
    if (stream !== connection) return;
    let data: ServerEvent;
    try {
      data = JSON.parse(message.data) as ServerEvent;
    } catch {
      return;
    }
    if (!data || typeof data.event !== "string") return;
    // 没有 id 行的临时事件会继承上一条的 lastEventId，应以消息正文为准。
    const id = Number(data.id ?? message.lastEventId);
    if (!Number.isSafeInteger(id) || id < 0 || (id > 0 && id <= lastEventId)) return;
    if (id) {
      lastEventId = id;
      persistCursor();
    }
    for (const handler of handlers) {
      try {
        handler(data);
      } catch {
        // 单个处理函数出错不能影响其它订阅者
      }
    }
  };
}

export function disconnectStream() {
  stream?.close();
  stream = null;
  emitState(false);
}

/** 页面回到前台：重建连接（EventSource 攒着旧游标的原生重连在休眠后不可靠）。 */
export function reconnectStream() {
  disconnectStream();
  connectStream();
}

/** 记录页面不可见：断开连接，避免后台页面持续占用事件队列。 */
export function pauseStream() {
  stream?.close();
  stream = null;
}

export function isConnected(): boolean {
  return online;
}
