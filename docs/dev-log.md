# FieldServer 开发记录

## 项目目标

基于 .NET 10 的可扩展游戏服务器：YAML 配置驱动、WebSocket 房间通信、玩家移动、5v5 玩家对战。
测试端使用 Python（venv + websockets 库），位于 `tests/`。
另附 3D 实时监控台 dashboard（Vite + TS + Three.js），位于 `dashboard/`。

## 架构总览

```
rooms.yaml ──► FieldServerOptions (IOptions)
                      │
Program.cs (组合根/DI) │
                      ▼
WebSocketSession      协议层：WS 帧读取、JSON 解析、断连清理
      │
      ▼
MessageDispatcher     路由层：按消息 type 分发
      │
      ▼
IMessageHandler ◄──── 业务层：join/leave/chat/ping/move/battle_*/watch_all（★扩展点）
      │
      ├──────────────► IRoomManager / IRoom          房间：成员管理、广播
      ├──────────────► IMovementManager / IRoomMovement  移动：位置表+校验（挂载在房间上）
      ├──────────────► IBattleManager / IBattle      对战：5v5 状态机（挂载在房间上）
      └──────────────► IGlobalObserver               全局观察者：dashboard 事件总线
                        （Room/Battle 广播出口处 Fanout，只读不影响游戏逻辑）
```

目录：

```
FieldServer/
├── rooms.yaml                  # 配置入口：房间数/容量/对战参数
├── Configuration/              # FieldServerOptions（含 BattleOptions）
├── Connections/                # IClientConnection / WebSocketClientConnection
│                               #   每连接独立 Channel 发送队列，慢消费者自动断开
├── Endpoints/                  # HTTP 端点统一管理（DebugEndpoints：服务信息/房间/对战/移动状态；
│                               #   WeatherEndpoints：示例 API；新增 = MapXxxEndpoints + Program.cs 调一行）
├── Messaging/                  # 消息契约 / 分发器 / 处理器
│   └── Handlers/               #   join/leave/chat/ping/move + battle_join/leave/action
├── Rooms/                      # 房间领域层（ConcurrentDictionary，无全局锁）
├── Movement/                   # 移动领域层（位置表+边界/速度校验，挂载在房间上）
├── Battle/                     # 对战领域层（状态机，独立于房间可挂载）
└── Services/                   # WebSocket 会话层
tests/
├── ws_bench.py                 # 128 房间通信压测/验证
├── movement_test.py            # 移动功能验证
├── watch_test.py               # 全局观察者（dashboard 通道）验证
├── battle_test.py              # 5v5 对战功能验证
├── ratelimit_test.py           # 限流与消息约束验证 ★P0 新增
├── sim_client.py               # 单房间互动模拟（dashboard 演示）
└── sim_activity.py             # 多房间活动模拟（dashboard 演示）
dashboard/                      # 3D 房间预览台（Vite + TS + Three.js）
├── vite.config.ts              #   /ws 与调试端点代理到 127.0.0.1:5000
└── src/                        #   net（观察者WS/快照拉取）/ state（按选中房过滤）/ scene（单房3D）/ hud（列表面板）
```

## 关键设计决策

1. **扩展点 = IMessageHandler**：新功能 = 新建 Handler 类 + Program.cs 注册一行 DI。
   无需改动分发器、会话层等既有代码。
2. **每连接有界发送队列（Channel）**：广播只入队不阻塞；队列持续满 = 慢消费者，
   主动断开以保护服务器与房间其他成员。
3. **广播只序列化一次**：`EnqueueRaw(byte[])` 共享载荷。
4. **Battle 与 Room 组合而非侵入**：房间是通信容器，对战按需挂载
   （`BattleManager.GetOrCreateBattle(roomId)`），房间层零修改即获得对战能力。
5. **对战状态机**：`Waiting`（组队）→ 满员自动 `InProgress` → 团灭 `Finished`
   → 广播结果后立即重置回 `Waiting`，可无缝开新一场。
6. **线程安全**：Battle 内所有状态修改在 `_gate` 锁内完成；因发送均为入队操作
   （非阻塞），锁内广播安全。房间用 ConcurrentDictionary + Interlocked 计数。
7. **断连/退房联动**：`RoomHelper.LeaveRoom` 统一处理——离开房间时自动退出
   该房对战并清理位置；对战中退出按阵亡处理并广播 `battle_player_died(reason=leave)`。
8. **移动与房间组合**：与 Battle 同一模式，`MovementManager.GetOrCreateMovement(roomId)`
   懒创建，房间层零修改。入房在场地中心生成出生点（`joined` 载荷携带 x/y）。
9. **服务器权威移动**：边界钳制（越界收敛到场地边缘）+ 速度上限校验
   （距离 > MoveSpeed × 间隔 × 容差视为瞬移，拒绝且位置不变）。
   出生后首次移动不限速（视为进场定位）。moved 广播含发送者，作为权威位置回执。
10. **全局观察者零侵入**：广播只有一个出口（Room.Broadcast / Battle.Broadcast），
    在该处把已序列化载荷 Fanout 给观察者连接——复用同一份字节，无二次序列化。
    观察者不入房、只收不发；断连时随会话清理注销。这是"全服观战"，
    也为阶段 3（单房观战）铺好了路。
11. **观察者订阅过滤 ★P0**：`watch_all` 可带 `roomId`，`GlobalObserver.Fanout(roomId, payload)`
    在出口处按订阅过滤，监控端不必解析全服流量；不带 `roomId` = 全服（dashboard 保留全服日志）。
12. **观察者丢帧不断连 ★P0**：观察者连接切换为 `DropOldest` 队列（容量 `ObserverQueueCapacity`），
    洪峰下丢最旧帧而不是当作慢消费者断开；玩家连接仍是"队列持续满 = 主动断开"。
13. **观察者只读隔离 ★P0**：注册后除 `watch_all` / `ping` 外的业务消息在分发器层一律拒绝；
    已入房连接不能注册观察者（避免成员广播与 Fanout 重复投递）。
14. **每连接令牌桶限流 ★P0**：会话层按消息类型分桶（`RateLimit.*`，单调时钟），
    超限只回 error；累计超限达 `MaxViolations` 才断开，防止无限刷 error 造成放大。
    chat 另有 `MaxChatLength` 长度上限（单条 chat 会放大到整房间 + 全部观察者）。

## 消息协议

客户端 → 服务器：`{ "type": "...", "data": { ... } }`

| type | data | 说明 |
|---|---|---|
| `join` | `{roomId}` | 加入房间（自动离开旧房间） |
| `leave` | `{}` | 离开当前房间 |
| `chat` | `{content}` | 房间广播（含发送者回执） |
| `ping` | `{timestamp}` | 延迟测量 |
| `move` | `{x, y}` | 移动（边界钳制 + 速度校验，x/y 必填且须为数字） |
| `battle_join` | `{team?}` | 加入当前房间对战（team 可省略=自动分配） |
| `battle_leave` | `{}` | 退出对战（不退出房间） |
| `battle_action` | `{action:"attack", targetId}` | 战斗动作 |
| `watch_all` | `{roomId?}` | 注册为观察者（dashboard）；省略 roomId = 全服事件，指定 = 只收该房间事件。注册后连接只读 |

服务器 → 客户端：`joined`（含出生坐标 x/y）`left` `chat` `pong` `system` `error`
`watching`（观察者回执，含房间数/观察者数/订阅的 roomId）+
移动事件 `moved`（房间广播，含发送者作为权威回执）+
对战事件 `battle_joined` `battle_player_joined` `battle_player_left`
`battle_started` `battle_action_event` `battle_player_died` `battle_ended`。

## 对战规则（rooms.yaml 可配）

```yaml
FieldServer:
  Battle:
    TeamSize: 5        # 每队人数（5 即 5v5，改 3 即 3v3）
    PlayerHp: 100      # 初始血量
    AttackDamage: 20   # 单次攻击伤害
    AttackRange: 10    # 攻击距离（0 = 不校验）★ 阶段1新增
```

- 两队均满员自动开战；全队阵亡判负；对战中断连/退赛按阵亡处理。
- 约束：不能攻击队友/阵亡者/未开战时攻击；未加入房间不能参战。
- **攻击距离（阶段 1）**：攻击时查双方位置（`IRoomMovement.TryGet`），
  距离 > AttackRange → 报错"目标超出攻击范围"，不产生伤害事件；
  位置缺失（未追踪/已离场）报"无法获取双方位置"。比较用距离平方，避免开方。

## 移动规则（rooms.yaml 可配）

```yaml
FieldServer:
  Movement:
    FieldWidth: 100      # 场地 [0,100] × [0,100]
    FieldHeight: 100
    MoveSpeed: 10        # 速度上限（单位/秒）
    SpeedTolerance: 1.5  # 校验容差倍率（容忍客户端 tick 抖动）
    VisionRange: 15      # 视野半径（0 = 全房间广播）★ 阶段1新增
```

- 出生点 = 场地中心；出生后首次移动不限速（进场定位）。
- 越界坐标钳制到场地边缘；超速移动拒绝（位置不变）并回报 error。
- **视野 AOI（阶段 1）**：`moved` 只投递给"接收者位置 ± VisionRange 内"的成员；
  移动者本人必收（权威位置回执）；查不到位置记录的成员宁多勿漏。
  chat/system 等不走 AOI（全房间可达）；dashboard 全局观察者不受过滤影响，
  始终收全量事件。视野外玩家走进范围后，其下一次 moved 自然刷新到客户端。

## 服务端保护（rooms.yaml 可配）★P0

```yaml
FieldServer:
  MaxChatLength: 200        # chat 内容最大字符数
  ObserverQueueCapacity: 8192  # 观察者发送队列容量（满时丢最旧帧，不断连）
  RateLimit:                # 每连接令牌桶，数值为每秒消息数；0 = 不限流
    Enabled: true
    Default: 60             # 未单独配置的类型
    Move: 30
    Chat: 200               # 需容纳客户端突发（ws_bench 每连接连发 100 条）
    BattleAction: 20
    BurstMultiplier: 2      # 桶容量 = 速率 × 倍率
    MaxViolations: 2000     # 累计超限达到该次数即断开连接
```

- 超限只回 `error`（"操作过于频繁，请稍后再试"），连接保持；累计超限达 `MaxViolations` 才断开。
- 观察者（`watch_all`）为只读通道：业务消息在分发器层被拒；洪峰下丢帧而不是被踢。

## 踩坑记录

**并发释放竞态（已修复）**：A 断连清理时向 B 广播，B 恰好也在释放，
`EnqueueRaw` 中 `_closed.Cancel()` 抛出 `ObjectDisposedException` 导致 Kestrel
连接级未处理异常。修复：`Cancel()` 加容错；同时对战中离开的玩家立即移出
成员表，不再向已断开连接广播（顺带消除"队列溢出"噪音告警）。

**JsonElement.TryGetDouble 陷阱（已修复）**：非 Number 元素调用 `TryGetDouble`
抛 `InvalidOperationException`（而非返回 false），异常穿透 Handler 直接杀死会话。
修复：先判 `ValueKind == JsonValueKind.Number`；同时在会话层给 DispatchAsync
加了兜底 catch——单条消息的处理器异常只回 error 并记日志，不再断开连接。

**"{}" 不等于 (0,0)**：STJ 反序列化 `MovePayload(double X, double Y)` 时缺字段
静默取默认值 0，`{}` 会变成合法移动到原点。修复：move 改为直接从 JsonElement
逐字段校验，缺字段/非数字/非有限值一律拒绝。

**appsettings.json 未加载（已修复）★P0**：从仓库根用 `dotnet path/to/FieldServer.dll` 启动时，
content root = 当前工作目录，`appsettings.json`（在 `FieldServer/` 下）不会被加载，
日志级别回落默认值，每条 WS 连接刷 4 行 Hosting/Routing 日志（控制台噪音）。
修复：`Program.cs` 统一从 `AppContext.BaseDirectory` 加载 YAML 与 JSON 配置
（`rooms.yaml` 本来就读程序集目录，之前只有它生效）。

**限流阈值必须容纳压测突发 ★P0**：`ws_bench.py` 每连接连发 100 条 chat，
`RateLimit.Chat` 过低会让"零丢失"结论不成立（限流拒绝 = 丢消息）。
现在 Chat=200/s × BurstMultiplier 2 = 容量 400；`ws_bench.py` 会统计限流拒绝并告警。
同理 `MaxViolations` 取 2000：一次性突发不应把连接踢掉，只有持续洪泛才断开。

## 验证结果（Apple M1 Max / .NET 10.0.400 / Python 3.12）

### 全局观察者（tests/watch_test.py）—— 全部 PASS

| 测试 | 内容 | 结果 |
|---|---|---|
| 注册 | watch_all → watching 回执（房间数/观察者数） | 正确 |
| 多房间事件 | 不入房收到房间50/51的 moved/chat | 正确 |
| 隔离性 | 非观察者收不到他房间事件 | 正确 |
| 对战事件 | battle_started/action/ended 全收到 | 正确 |
| 断连 | 观察者断开不影响房间通信 | 正确 |
| 订阅过滤 ★P0 | `watch_all {roomId:53}` 只收到房间 53 事件（房间 54 收不到） | 正确 |
| 只读隔离 ★P0 | 观察者发 join/chat/move 全部被拒；已入房连接注册观察者被拒 | 正确 |
| 洪峰不断连 ★P0 | 观察者暂停读取 + 64 连接 × 300 条 chat 洪峰后仍能 ping/pong（队列满丢最旧帧） | 正确 |

dashboard 端到端（经 vite 代理）：moved/chat/battle_* 全类型事件流验证通过。

### 限流与消息约束（tests/ratelimit_test.py）—— 全部 PASS ★P0

| 测试 | 内容 | 结果 |
|---|---|---|
| move 限流 | 突发 200 条 move → 140 条被限流；冷却后仍可正常移动 | 正确 |
| chat 限流 | 突发 1000 条 chat → 597 条被限流；连接存活（ping 有 pong） | 正确 |
| 连接隔离 | A 被限流时 B 正常收发 | 正确 |
| chat 长度 | 201 字符被拒；200 字符正常送达 | 正确 |

**dashboard 改版（单房间预览）**：从"128 地块总览"改为 **左侧房间列表 ｜ 右侧 3D 顶视预览**。
未选中时 3D 画布为暗色中立背景（不渲染任何房间数据）；点击列表项才
`GET /movement/{roomId}` 拉取该房位置快照并订阅后续事件流——
`GameState` 按 selectedRoom 过滤 moved/battle_*（日志不受过滤影响，仍见全服动态）；
快照返回前若已切换房间则丢弃（竞态防护）。再点同一项/点击空白画布/ESC = 取消预览。
成员数轮询保持全局（列表人数徽标需要）。验证：vite build 通过；
`/movement/{roomId}` 快照可达；四套回归全绿。

### 移动（tests/movement_test.py）—— 全部 PASS

| 测试 | 内容 | 结果 |
|---|---|---|
| 错误处理 | 未入房移动 / 非法参数（缺字段、非数字） | 正确报错且不断连 |
| 出生点 | joined 携带场地中心坐标 (50, 50) | 正确 |
| 基本移动 | move → 本人收 moved 回执 + 房间广播 | 正确 |
| 边界钳制 | (9999, -5) → 钳制到 (100, 0) | 正确 |
| 速度校验 | 合法速度通过；瞬移拒绝且位置不变；冷却后可继续 | 正确 |
| 视野 AOI ★阶段1 | 相距79/50 收不到 moved；相距14 进入视野即刷新；chat 不受限；本人必收复核 | 正确 |
| 清理 | 退房/断连后位置表清空 | 正确 |

### 5v5 对战（tests/battle_test.py）—— 全部 PASS

| 测试 | 内容 | 结果 |
|---|---|---|
| 错误处理 | 未入房参战 / 未开战攻击 / 攻击队友 | 正确报错 |
| 完整对局 | 5v5 自动开战→攻击→团灭→A 胜→自动重置→可再开 | 全链路正确 |
| 断连处理 | 对战中断连广播 `reason=leave`，B 队获胜 | 正确 |
| 攻击距离 ★阶段1 | 近身成功；相距40超程被拒（无伤害事件）；走近至9后成功 | 正确 |
| 走位对局 ★阶段1 | B队散开远处 A队仅对应近身位可击杀；斜线21.5超程被拒；逐对集火 A 胜 | 正确 |
| 并行对战 | 16 房间 × 5v5 同时打完 | 全部正常 |

### 128 房间通信（tests/ws_bench.py）—— PASS

1024 连接，819,200 条投递 0 丢失，吞吐 ~166k msg/s（Python 客户端侧瓶颈），
断连后服务器成员自动清零，服务器日志 0 异常、0 告警（限流未触发）。

## 常用命令

```bash
dotnet build FieldServer -c Release                                          # 构建
dotnet FieldServer/bin/Release/net10.0/FieldServer.dll --urls http://127.0.0.1:5000  # 运行
venv/bin/python tests/ws_bench.py                                            # 房间通信回归
venv/bin/python tests/movement_test.py                                       # 移动功能回归
venv/bin/python tests/watch_test.py                                          # 观察者通道回归
venv/bin/python tests/battle_test.py                                         # 对战功能回归
venv/bin/python tests/ratelimit_test.py                                      # 限流与消息约束回归

# dashboard 实时监控台（需先启动 FieldServer）
cd dashboard && npm install && npm run dev                                   # 打开 http://localhost:5173
venv/bin/python tests/sim_activity.py                                        # 可选：制造演示活动（房间3/7移动+房间9循环5v5）
```

HTTP 调试端点：`GET /rooms`（房间状态）、`GET /battles/{roomId}`（对战状态）、
`GET /movement/{roomId}`（房间内玩家位置）。

## 后续计划

见 [roadmap.md](roadmap.md)：~~阶段 1 攻击距离判定 + 视野 AOI~~（已完成）→
阶段 3 观战模式 → 阶段 4 回收与动态开房 → 阶段 5 匹配与认证。
