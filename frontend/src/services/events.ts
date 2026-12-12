// SSE 事件流：断线自动重连、按游标增量续传、前台/后台切换。
// 事件只做分发，刷新与提示由 store 注册的处理函数决定。

import type { ServerEvent } from "../types";

type EventHandler = (data: ServerEvent) => void;
type StateHandler = (online: boolean) => void;

const CURSOR_KEY = "courseark.lastEventId";

let stream: EventSource | null = null;
let lastEventId = 0;
let lastSeen = 0;
let handlers: EventHandler[] = [];
let stateHandlers: StateHandler[] = [];
let online = false;

try {
  lastEventId = Number(sessionStorage.getItem(CURSOR_KEY) || 0) || 0;
  lastSeen = lastEventId;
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
  const cursor = lastEventId > 0 ? `?last_event_id=${lastEventId}` : "";
  stream = new EventSource(`/api/events/stream${cursor}`);
  stream.onopen = () => emitState(true);
  stream.onerror = () => emitState(false);
  stream.onmessage = (message) => {
    const id = Number(message.lastEventId) || 0;
    // 重连时服务端会补发游标之后的持久事件；同一 id 只处理一次
    if (id && id <= lastSeen) return;
    if (id) {
      lastSeen = Math.max(lastSeen, id);
      lastEventId = lastSeen;
      persistCursor();
    }
    let data: ServerEvent;
    try {
      data = JSON.parse(message.data) as ServerEvent;
    } catch {
      return;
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
