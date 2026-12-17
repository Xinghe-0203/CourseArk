import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

class Stream {
  static all: Stream[] = [];
  onopen = () => {};
  onerror = () => {};
  onmessage = (_data: { data: string; lastEventId: string }) => {};
  close = vi.fn();
  constructor(public url: string) {
    Stream.all.push(this);
  }
  send(id: number, last = id) {
    this.onmessage({ data: JSON.stringify({ event: "log", id }), lastEventId: String(last) });
  }
}

const saved = new Map<string, string>();

beforeEach(() => {
  Stream.all = [];
  saved.clear();
  vi.resetModules();
  vi.stubGlobal("EventSource", Stream);
  vi.stubGlobal("sessionStorage", {
    getItem: (key: string) => saved.get(key),
    setItem: (key: string, value: string) => saved.set(key, value),
  });
});

afterEach(() => vi.unstubAllGlobals());

describe("事件流", () => {
  it("首次有限回放，续传时保留有效游标，临时事件不会被去重", async () => {
    const events = await import("./events");
    const seen: number[] = [];
    events.onServerEvent((record) => seen.push(record.id));
    events.connectStream();
    const first = Stream.all[0];
    expect(first.url).toBe("/api/events/stream?tail=100");
    first.send(4);
    first.send(4);
    first.send(0, 4);
    first.onmessage({ data: "{bad", lastEventId: "5" });
    expect(events.currentLastEventId()).toBe(4);
    events.reconnectStream();
    const second = Stream.all[1];
    expect(first.close).toHaveBeenCalledOnce();
    expect(second.url).toBe("/api/events/stream?last_event_id=4");
    second.onopen();
    first.onerror();
    first.send(7);
    second.send(5);
    expect(events.isConnected()).toBe(true);
    expect(seen).toEqual([4, 0, 5]);
    expect(saved.get("courseark.lastEventId")).toBe("5");
    events.disconnectStream();
  });

  it("忽略异常的本机游标", async () => {
    saved.set("courseark.lastEventId", "Infinity");
    const events = await import("./events");
    events.connectStream();
    expect(Stream.all[0].url).toContain("tail=100");
    events.disconnectStream();
  });
});
