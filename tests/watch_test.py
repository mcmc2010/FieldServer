#!/usr/bin/env python3
"""FieldServer 全局观察者（dashboard 通道）功能验证。

用法:
    venv/bin/python tests/watch_test.py [--url ws://127.0.0.1:5000/ws]

验证内容:
    1. watch_all 注册成功，收到 watching 回执
    2. 观察者收到多个房间的 moved/chat 广播（本人不入房）
    3. 非观察者收不到其他房间事件（隔离性对照）
    4. 观察者收到对战事件（battle_started/action/ended）
    5. 观察者断连后不影响房间通信
    6. watch_all 指定 roomId：只收到该房间事件（服务端过滤）
    7. 观察者只读隔离：业务消息被拒；已入房连接不能注册观察者
    8. 洪峰下观察者不断连（观察者队列满时丢最旧帧，不当作慢消费者踢掉）
"""
import argparse
import asyncio
import json

from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

FAILURES: list[str] = []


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

    async def wait_for(self, msg_type: str, timeout: float = 10, pred=None) -> dict:
        deadline = asyncio.get_event_loop().time() + timeout
        while True:
            for e in self.events:
                if e["type"] == msg_type and (pred is None or pred(e)):
                    return e
            if asyncio.get_event_loop().time() > deadline:
                raise TimeoutError(f"等待 {msg_type} 超时")
            await asyncio.sleep(0.01)

    async def close(self):
        if self._recv_task:
            self._recv_task.cancel()
        if self.ws:
            try:
                await self.ws.close()
            except ConnectionClosed:
                pass

    def pause(self):
        """停止读取（模拟卡顿的监控端 / 慢消费者）。"""
        if self._recv_task:
            self._recv_task.cancel()
            self._recv_task = None

    def resume(self):
        self._recv_task = asyncio.create_task(self._recv_loop())


async def join_room(client: Client, room_id: int):
    await client.send("join", {"roomId": room_id})
    joined = await client.wait_for("joined")
    client.id = joined["data"]["connectionId"]


async def main() -> int:
    parser = argparse.ArgumentParser(description="FieldServer 观察者验证")
    parser.add_argument("--url", default="ws://127.0.0.1:5000/ws")
    args = parser.parse_args()

    print("[测试1] watch_all 注册")
    watcher = Client()
    await watcher.open(args.url)
    await watcher.send("watch_all", {})
    watching = await watcher.wait_for("watching")
    check("收到 watching 回执", watching["data"]["roomCount"] == 128,
          json.dumps(watching["data"]))

    print("[测试2] 观察者收到多房间 moved/chat（不入房）")
    p1, p2 = Client(), Client()
    await p1.open(args.url)
    await p2.open(args.url)
    await join_room(p1, 50)
    await join_room(p2, 51)
    await p1.send("move", {"x": 60, "y": 60})
    await p1.send("chat", {"content": "hello from room 50"})
    await p2.send("move", {"x": 30, "y": 30})

    m50 = await watcher.wait_for("moved", pred=lambda e: e["data"]["roomId"] == 50)
    m51 = await watcher.wait_for("moved", pred=lambda e: e["data"]["roomId"] == 51)
    check("收到房间50的 moved", m50["data"]["connectionId"] == p1.id)
    check("收到房间51的 moved", m51["data"]["connectionId"] == p2.id)
    c50 = await watcher.wait_for("chat", pred=lambda e: e["data"]["roomId"] == 50)
    check("收到房间50的 chat", c50["data"]["content"] == "hello from room 50")

    print("[测试3] 非观察者隔离性")
    check("p2(房间51) 收不到房间50的 chat",
          all(e["data"].get("roomId") != 51 or True for e in p2.all("chat")) and len(p2.all("chat")) == 0)

    print("[测试4] 观察者收到对战事件")
    room_id = 52
    team = [Client() for _ in range(10)]
    for c in team:
        await c.open(args.url)
    await asyncio.gather(*(join_room(team[i], room_id) for i in range(10)))
    await asyncio.gather(*(team[i].send("battle_join", {"team": "A" if i < 5 else "B"})
                           for i in range(10)))
    started = await watcher.wait_for("battle_started", timeout=15,
                                     pred=lambda e: e["data"]["roomId"] == room_id)
    check("收到 battle_started", len(started["data"]["players"]) == 10)

    a0, b0 = team[0], team[5]
    await a0.send("battle_action", {"action": "attack", "targetId": b0.id})
    act = await watcher.wait_for("battle_action_event",
                                 pred=lambda e: e["data"]["roomId"] == room_id)
    check("收到 battle_action_event", act["data"]["actorId"] == a0.id and act["data"]["damage"] == 20)

    # A 队歼灭 B 队
    async def attack_loop(attacker: Client, targets: list[Client]):
        while True:
            died = {e["data"]["playerId"] for e in attacker.all("battle_player_died")}
            alive = [t for t in targets if t.id not in died]
            if not alive:
                return
            await attacker.send("battle_action", {"action": "attack", "targetId": alive[0].id})
            await asyncio.sleep(0.02)

    await asyncio.gather(*(attack_loop(team[i], team[5:]) for i in range(5)),
                         watcher.wait_for("battle_ended", timeout=60,
                                          pred=lambda e: e["data"]["roomId"] == room_id))
    ended = [e for e in watcher.all("battle_ended") if e["data"]["roomId"] == room_id][-1]
    check("收到 battle_ended", ended["data"]["winnerTeam"] == "A")

    print("[测试5] 观察者断连不影响房间通信")
    await watcher.close()
    await asyncio.sleep(0.3)
    await p1.send("chat", {"content": "still alive"})
    reply = await p1.wait_for("chat", pred=lambda e: e["data"]["content"] == "still alive")
    check("观察者断开后房间通信正常", reply["data"]["from"] == p1.id)

    await asyncio.gather(p1.close(), p2.close(), *(c.close() for c in team))

    print("[测试6] watch_all 指定 roomId（服务端按房间过滤）")
    room_watcher = Client()
    await room_watcher.open(args.url)
    await room_watcher.send("watch_all", {"roomId": 53})
    watching2 = await room_watcher.wait_for("watching")
    check("watching 回执携带 roomId", watching2["data"].get("roomId") == 53,
          json.dumps(watching2["data"]))

    q1, q2 = Client(), Client()
    await q1.open(args.url)
    await q2.open(args.url)
    await join_room(q1, 53)
    await join_room(q2, 54)
    await q1.send("chat", {"content": "in room 53"})
    await q2.send("chat", {"content": "in room 54"})
    await room_watcher.wait_for("chat", pred=lambda e: e["data"]["roomId"] == 53)
    await asyncio.sleep(0.6)
    check("收到订阅房间 53 的 chat",
          any(e["data"]["content"] == "in room 53" for e in room_watcher.all("chat")))
    seen_rooms = sorted({e["data"]["roomId"] for e in room_watcher.events if "roomId" in e["data"]})
    check("未收到未订阅房间 54 的事件", seen_rooms == [53], f"收到房间: {seen_rooms}")

    print("[测试7] 观察者只读隔离")
    await room_watcher.send("join", {"roomId": 53})
    await room_watcher.send("chat", {"content": "observer tries to talk"})
    await room_watcher.send("move", {"x": 1, "y": 1})
    await asyncio.sleep(0.5)
    check("观察者业务消息被拒", sum("只读" in e for e in room_watcher.errors) >= 3,
          f"errors={room_watcher.errors}")

    await q1.send("watch_all", {})
    await asyncio.sleep(0.4)
    check("已入房连接注册观察者被拒",
          any("观察者不能加入房间" in e for e in q1.errors), f"errors={q1.errors}")
    check("q1 未收到 watching 回执", len(q1.all("watching")) == 0)

    print("[测试8] 洪峰下观察者不断连（队列满丢最旧帧）")
    flood_conns, flood_msgs = 64, 300
    flood_rooms = list(range(60, 60 + flood_conns))
    senders = [Client() for _ in flood_rooms]
    await asyncio.gather(*(c.open(args.url) for c in senders))
    await asyncio.gather(*(join_room(senders[i], flood_rooms[i]) for i in range(flood_conns)))

    flood_watcher = Client()
    await flood_watcher.open(args.url)
    await flood_watcher.send("watch_all", {})
    await flood_watcher.wait_for("watching")
    flood_watcher.pause()  # 停止读取：模拟卡顿的监控端（慢消费者）

    async def flood(c: Client):
        for i in range(flood_msgs):
            await c.send("chat", {"content": f"flood {i}"})

    await asyncio.gather(*(flood(c) for c in senders))
    await asyncio.sleep(2.0)
    flood_watcher.resume()
    await flood_watcher.send("ping", {"timestamp": 7})
    try:
        pong = await flood_watcher.wait_for("pong", timeout=30)
        check("洪峰后观察者连接仍存活（未因队列溢出被踢）", pong["data"]["timestamp"] == 7)
    except TimeoutError:
        check("洪峰后观察者连接仍存活（未因队列溢出被踢）", False, "未收到 pong（连接可能被断开）")

    await asyncio.gather(*(c.close() for c in senders), flood_watcher.close(),
                         room_watcher.close(), q1.close(), q2.close())

    print()
    if FAILURES:
        print(f"FAIL: {len(FAILURES)} 项未通过: {FAILURES}")
        return 1
    print("全部观察者测试 PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
