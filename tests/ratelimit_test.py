#!/usr/bin/env python3
"""FieldServer 限流与消息约束验证。

用法:
    venv/bin/python tests/ratelimit_test.py [--url ws://127.0.0.1:5000/ws]

验证内容（与 rooms.yaml 的 RateLimit / MaxChatLength 一致）:
    1. move 限流：突发连发触发"操作过于频繁"，连接不断开，冷却后可继续移动
    2. chat 限流：突发连发触发限流，连接不断开
    3. 限流按连接隔离：A 被限流不影响 B
    4. chat 长度上限：超长被拒，边界长度正常送达
"""
import argparse
import asyncio
import json

from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

FAILURES: list[str] = []

MAX_CHAT_LENGTH = 200  # rooms.yaml: FieldServer.MaxChatLength
RATE_LIMIT_ERROR = "过于频繁"


def check(name: str, ok: bool, detail: str = ""):
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" - {detail}" if detail else ""))
    if not ok:
        FAILURES.append(name)


class Client:
    def __init__(self):
        self.ws = None
        self.id = ""
        self.events: list[dict] = []
        self.errors: list[str] = []
        self._recv_task: asyncio.Task | None = None

    async def open(self, url: str):
        self.ws = await connect(url, max_size=2**20)
        self._recv_task = asyncio.create_task(self._recv_loop())

    async def _recv_loop(self):
        try:
            async for raw in self.ws:
                msg = json.loads(raw)
                if msg.get("type") == "error":
                    self.errors.append(msg["data"]["content"])
                else:
                    self.events.append(msg)
        except (ConnectionClosed, asyncio.CancelledError):
            pass

    async def send(self, msg_type: str, data: dict):
        await self.ws.send(json.dumps({"type": msg_type, "data": data}))

    def all(self, msg_type: str) -> list[dict]:
        return [e for e in self.events if e["type"] == msg_type]

    def limited(self) -> int:
        return sum(RATE_LIMIT_ERROR in e for e in self.errors)

    async def wait_for(self, msg_type: str, timeout: float = 10, pred=None) -> dict:
        deadline = asyncio.get_event_loop().time() + timeout
        while True:
            for e in self.events:
                if e["type"] == msg_type and (pred is None or pred(e)):
                    return e
            if asyncio.get_event_loop().time() > deadline:
                raise TimeoutError(f"等待 {msg_type} 超时")
            await asyncio.sleep(0.01)

    async def join(self, room_id: int):
        await self.send("join", {"roomId": room_id})
        joined = await self.wait_for("joined")
        self.id = joined["data"]["connectionId"]

    async def close(self):
        if self._recv_task:
            self._recv_task.cancel()
        if self.ws:
            try:
                await self.ws.close()
            except ConnectionClosed:
                pass


async def test_move_rate_limit(url: str, room_id: int = 70):
    print(f"[测试1] move 限流（房间 {room_id}）")
    p = Client()
    await p.open(url)
    await p.join(room_id)

    # 突发连发 200 条：桶容量 = Move 30 × BurstMultiplier 2 = 60，超出部分被限流
    for i in range(200):
        await p.send("move", {"x": 50 + (i % 10), "y": 50})
    await asyncio.sleep(1.0)
    check("突发 move 触发限流", p.limited() > 0, f"限流 {p.limited()} 条 / 共 {len(p.errors)} 条 error")

    # 冷却后仍可正常移动（连接未被断开）
    await asyncio.sleep(2.0)
    await p.send("move", {"x": 51, "y": 50})
    moved = await p.wait_for("moved", timeout=5, pred=lambda e: e["data"]["x"] == 51)
    check("限流后连接仍可用（冷却后可移动）", moved["data"]["connectionId"] == p.id)
    await p.close()


async def test_chat_rate_limit(url: str, room_id: int = 71):
    print(f"[测试2] chat 限流（房间 {room_id}）")
    p = Client()
    await p.open(url)
    await p.join(room_id)

    # 突发连发 1000 条：桶容量 = Chat 200 × 2 = 400
    for i in range(1000):
        await p.send("chat", {"content": f"burst {i}"})
    await asyncio.sleep(1.5)
    check("突发 chat 触发限流", p.limited() > 0, f"限流 {p.limited()} 条")

    await p.send("ping", {"timestamp": 42})
    pong = await p.wait_for("pong", timeout=10)
    check("限流后连接仍存活（ping 有 pong）", pong["data"]["timestamp"] == 42)
    await p.close()


async def test_per_connection_isolation(url: str, room_a: int = 72, room_b: int = 73):
    print("[测试3] 限流按连接隔离")
    a, b = Client(), Client()
    await a.open(url)
    await b.open(url)
    await a.join(room_a)
    await b.join(room_b)

    for i in range(1000):
        await a.send("chat", {"content": f"flood {i}"})
    await asyncio.sleep(1.0)
    check("A 连接被限流", a.limited() > 0, f"限流 {a.limited()} 条")

    await b.send("chat", {"content": "b still fine"})
    chat = await b.wait_for("chat", timeout=10)
    check("B 连接不受影响", chat["data"]["content"] == "b still fine" and b.limited() == 0)
    await asyncio.gather(a.close(), b.close())


async def test_chat_length(url: str, room_id: int = 74):
    print(f"[测试4] chat 长度上限（房间 {room_id}，上限={MAX_CHAT_LENGTH}）")
    p = Client()
    await p.open(url)
    await p.join(room_id)

    await p.send("chat", {"content": "x" * (MAX_CHAT_LENGTH + 1)})
    await asyncio.sleep(0.4)
    check("超长 chat 被拒", any("消息过长" in e for e in p.errors), f"errors={p.errors}")

    ok_content = "y" * MAX_CHAT_LENGTH
    await p.send("chat", {"content": ok_content})
    chat = await p.wait_for("chat", timeout=10)
    check("边界长度正常送达", chat["data"]["content"] == ok_content)
    await p.close()


async def main() -> int:
    parser = argparse.ArgumentParser(description="FieldServer 限流与消息约束验证")
    parser.add_argument("--url", default="ws://127.0.0.1:5000/ws")
    args = parser.parse_args()

    await test_move_rate_limit(args.url)
    await test_chat_rate_limit(args.url)
    await test_per_connection_isolation(args.url)
    await test_chat_length(args.url)

    print()
    if FAILURES:
        print(f"FAIL: {len(FAILURES)} 项未通过: {FAILURES}")
        return 1
    print("全部限流测试 PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
