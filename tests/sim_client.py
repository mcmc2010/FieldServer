#!/usr/bin/env python3
"""FieldServer 单房间互动模拟客户端。

一批模拟玩家自由进入一个房间，分红蓝两队（A=蓝, B=红），
平时随机游走，开战后自动追击视野内最近的敌人并攻击；
一场结束后自动重新组队，循环开局。用于 dashboard 预览演示。

用法:
    venv/bin/python tests/sim_client.py [--room 3] [--players 10]
                                        [--url ws://127.0.0.1:5000/ws]
Ctrl+C 优雅退出（玩家自动断连，服务器侧自动清理）。
"""
import argparse
import asyncio
import json
import math
import random
import signal

from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

# 与 rooms.yaml 一致
FIELD_MIN, FIELD_MAX = 5.0, 95.0      # 游走范围（留边界余量）
ATTACK_RANGE = 10.0                   # Battle.AttackRange
TICK = 0.25                           # 行为节拍（秒）
STEP = 2.0                            # 每拍移动距离（2/0.25s = 8/s < 上限15/s）
ATTACK_CD = 0.5                       # 攻击间隔（秒）


class SimPlayer:
    def __init__(self, url: str, room_id: int, team: str, name: str, announce: bool = False):
        self.url = url
        self.room_id = room_id
        self.team = team
        self.name = name
        self.announce = announce  # 由 1 号玩家打印战况，避免刷屏

        self.ws = None
        self.id = ""
        self.x, self.y = 50.0, 50.0
        self.waypoint: tuple[float, float] | None = None

        self.joined_battle = False   # 已在对战（Waiting/InProgress）中
        self.fighting = False        # 当前场进行中
        self.alive = True
        self.teams: dict[str, str] = {}            # 玩家id -> 队伍（开战快照）
        self.enemy_pos: dict[str, tuple[float, float]] = {}  # 视野内敌人位置
        self.dead: set[str] = set()                # 本场已阵亡

    # ---------- 连接 ----------

    async def run(self):
        self.ws = await connect(self.url, max_size=2**20)
        await self._send("join", {"roomId": self.room_id})
        await self._send("battle_join", {"team": self.team})
        try:
            await asyncio.gather(self._recv_loop(), self._brain_loop())
        finally:
            try:
                await self.ws.close()
            except ConnectionClosed:
                pass

    async def _send(self, msg_type: str, data: dict):
        await self.ws.send(json.dumps({"type": msg_type, "data": data}))

    def _log(self, text: str):
        if self.announce:
            print(f"[{self.name}] {text}", flush=True)

    # ---------- 事件接收 ----------

    async def _recv_loop(self):
        async for raw in self.ws:
            msg = json.loads(raw)
            t, d = msg.get("type"), msg.get("data", {})

            if t == "joined":
                self.id = d["connectionId"]
                self.x, self.y = d["x"], d["y"]
            elif t == "battle_joined":
                self.joined_battle = True
                self.team = d["team"]
            elif t == "moved":
                cid = d["connectionId"]
                # 只跟踪敌人（敌我名单在开战快照里）；新进入视野的敌人由此纳入
                if self.teams.get(cid) is not None and self.teams[cid] != self.team:
                    self.enemy_pos[cid] = (d["x"], d["y"])
            elif t == "battle_started":
                self.fighting = True
                self.alive = True
                self.dead.clear()
                self.teams = {p["id"]: p["team"] for p in d["players"]}
                self.enemy_pos.clear()  # 等视野刷新重新纳入敌人位置
                self._log(f"⚔ 开战（{len(d['players'])} 人）")
            elif t == "battle_action_event":
                pass  # 伤害数值对决策无影响，忽略
            elif t == "battle_player_died":
                self.dead.add(d["playerId"])
                self.enemy_pos.pop(d["playerId"], None)
                if d["playerId"] == self.id:
                    self.alive = False
            elif t == "battle_ended":
                self.fighting = False
                self.joined_battle = False
                self._log(f"★ 结束：{d['winnerTeam'] or '平局'} 队胜"
                          f"（A存活 {d['teamAAlive']} / B存活 {d['teamBAlive']}）")
                await self._send("battle_join", {"team": self.team})  # 自动再组队
            elif t == "error":
                content = d.get("content", "")
                if "已满" in content:  # 本队满员：换边重试一次
                    other = "B" if self.team == "A" else "A"
                    self._log(f"{self.team} 队已满，换到 {other} 队")
                    await self._send("battle_join", {"team": other})

    # ---------- 行为循环 ----------

    async def _brain_loop(self):
        attack_ready = 0.0
        while True:
            await asyncio.sleep(TICK)
            attack_ready -= TICK

            # 未组队成功时周期性重试（例如上一场进行中才来）
            if not self.joined_battle and not self.fighting:
                await self._send("battle_join", {"team": self.team})

            if self.fighting and self.alive:
                target = self._nearest_enemy()
                if target is not None:
                    tid, (tx, ty) = target
                    dist = math.hypot(tx - self.x, ty - self.y)
                    if dist <= ATTACK_RANGE - 1.0:  # 留 1 单位余量防边界抖动
                        if attack_ready <= 0:
                            await self._send("battle_action",
                                             {"action": "attack", "targetId": tid})
                            attack_ready = ATTACK_CD
                        continue  # 站桩输出，不移动
                    self._step_toward(tx, ty)
                    await self._send_move()
                    continue

            # 自由移动：随机游走（到达或超时换目标点）
            if self.waypoint is None or self._dist_to(*self.waypoint) < 1.5 \
                    or random.random() < 0.02:
                self.waypoint = (random.uniform(FIELD_MIN, FIELD_MAX),
                                 random.uniform(FIELD_MIN, FIELD_MAX))
            self._step_toward(*self.waypoint)
            await self._send_move()

    def _nearest_enemy(self) -> tuple[str, tuple[float, float]] | None:
        best, best_d = None, float("inf")
        for pid, pos in self.enemy_pos.items():
            if pid in self.dead or pid == self.id:
                continue
            if self.teams.get(pid) == self.team:
                continue
            d = math.hypot(pos[0] - self.x, pos[1] - self.y)
            if d < best_d:
                best, best_d = (pid, pos), d
        return best

    def _dist_to(self, tx: float, ty: float) -> float:
        return math.hypot(tx - self.x, ty - self.y)

    def _step_toward(self, tx: float, ty: float):
        dx, dy = tx - self.x, ty - self.y
        dist = math.hypot(dx, dy)
        if dist < 1e-6:
            return
        step = min(STEP, dist)
        self.x = min(100.0, max(0.0, self.x + dx / dist * step))
        self.y = min(100.0, max(0.0, self.y + dy / dist * step))

    async def _send_move(self):
        await self._send("move", {"x": round(self.x, 2), "y": round(self.y, 2)})


async def main() -> int:
    parser = argparse.ArgumentParser(description="FieldServer 单房间互动模拟客户端")
    parser.add_argument("--url", default="ws://127.0.0.1:5000/ws")
    parser.add_argument("--room", type=int, default=3)
    parser.add_argument("--players", type=int, default=10)
    args = parser.parse_args()

    players = [
        SimPlayer(args.url, args.room,
                  team="A" if i % 2 == 0 else "B",
                  name=f"P{i}", announce=(i == 0))
        for i in range(args.players)
    ]
    print(f"模拟 {args.players} 名玩家进入房间 {args.room}"
          f"（A队={sum(1 for p in players if p.team == 'A')} / "
          f"B队={sum(1 for p in players if p.team == 'B')}），Ctrl+C 退出", flush=True)

    # 显式信号处理：Ctrl+C / SIGTERM → 取消全部玩家任务，
    # 各自 finally 关闭 WebSocket（nohup 后台下也可靠，服务器侧自动清理成员）
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:  # 非 Unix 平台回退到默认 KeyboardInterrupt 行为
            pass

    tasks = [asyncio.create_task(p.run()) for p in players]
    await stop.wait()
    print("正在退出，断开全部连接...", flush=True)
    for t in tasks:
        t.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
