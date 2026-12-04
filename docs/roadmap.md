# FieldServer 开发路线图

> 当前状态：通信层 + 房间 + 移动（含 AOI 视野）+ 5v5 对战（含攻击距离）+ 全局观察者通道（3D 监控台 dashboard）
> ✅ 阶段 1 已完成：攻击距离判定 + 视野距离（AOI）—— 用户要求将两项合并交付，
> 阶段 2 的 AOI 广播主体已在阶段 1 落地（见下），四套回归全绿（见 dev-log.md）。
> 以下按优先级分阶段，每个阶段都可独立交付、独立验证，不破坏既有测试。

## 阶段 1：移动与对战联动（攻击距离 + 视野距离）✅ 已完成

**价值**：让"移动"真正影响"对战"，从演示走向玩法。

- ✅ `Battle` 注入 `IMovementManager`，攻击时校验攻击者与目标的距离：
  - `BattleOptions` 增加 `AttackRange=10`（YAML 可配，0=关闭）
  - `battle_action attack` 超出距离 → 报错"目标超出攻击范围"，无伤害事件
  - 位置缺失 → 报"无法获取双方位置"
- ✅ 视野距离（AOI 投递，随本阶段一并实现）：
  - `MovementOptions.VisionRange=15`（YAML 可配，0=关闭）
  - `Room.Broadcast` 增加过滤器重载；`RoomMovement` 按接收者位置投递 moved
  - 本人必收（权威回执）、查不到位置宁多勿漏；chat/system 不走 AOI；
    dashboard 观察者收全量不受影响
- 测试（均已实现并 PASS）：
  - `movement_test.py` 视野用例：相距79/50 不刷新、相距14 进入视野即刷新
  - `battle_test.py` 距离用例：相距40超程被拒、走近至9成功；
    走位对局（双方散开→仅近身位可击杀→A 胜）

**改动面** ✅：`Battle.cs`（构造+Action 距离校验）、`BattleManager.cs`（注入）、
`FieldServerOptions.cs`（+AttackRange/+VisionRange）、`rooms.yaml`、
`IRoom.cs`/`Room.cs`（过滤器广播重载）、`RoomMovement.cs`（AOI 投递）、
`movement_test.py`、`battle_test.py`

## 阶段 2：AOI 区域广播（按距离圈定广播目标）

**价值**：大房间/高人数下降低带宽，是 MMO 式服务器的基础能力。

- ✅ **核心已随阶段 1 完成**：moved 按 VisionRange 过滤投递、本人必收、
  宁多勿漏、chat 不走 AOI、观察者收全量（详见阶段 1）
- 剩余可选项（视需要做，优先级降低）：
  - 视野边缘进入/离开显式事件（`entered`/`left`），目前依赖"下一次 moved 自然刷新"
  - moved 进入视野时补发一次他人当前位置快照（新入房/被遮挡后）
  - 网格化/分桶优化：视野判定当前是 O（房间人数） 遍历，人数上千再考虑
- 测试：已有视野用例覆盖核心行为

## 阶段 3：观战模式（已完成全服版基础）

**价值**：Battle 扩展点已预留（旁观者列表），验证架构扩展性。

- ~~全服观察者~~ ✅ 已完成：`watch_all` + `IGlobalObserver`，dashboard 已接入
- 剩余单房观战：`battle_watch` / `battle_unwatch` 消息，旁观者只收该房对战事件
- `Battle` 增加 `_watchers` 列表：广播目标 = 玩家 + 旁观者；
  `battle_action` 等操作仅玩家可用
- 对战中玩家阵亡后自动转为旁观者（现状是阵亡者留在玩家表，可复用）
- 测试：旁观者收到 `battle_started/ended` 全部事件、操作被拒、中途加入旁观

## 阶段 4：资源回收与动态开房

**价值**：长跑服务器的必要能力，目前三个 Manager 都只增不减。

- `BattleManager` / `MovementManager`：空闲实例定时回收
  （空表 + 超过 N 分钟无活动 → 移除）
- `RoomManager` 扩展动态开房：`POST /rooms` 创建房间（受上限保护）
- 后台服务用 `BackgroundService` 周期扫描，接口已隔离无需改调用方
- 测试：打一场对战后等待回收，`/battles/{roomId}` 回到 404；
  动态开房后可正常加入/移动/对战

## 阶段 5：匹配与认证（接入真实客户端前的最后一块）

- 认证：连接首条消息 `auth {token}` → Handler 注入验证服务，
  未认证连接仅允许 auth/ping；connectionId 换成账号 ID
- 匹配：`matchmake {mode:"5v5"}` → 匹配服务凑满 10 人自动拉进房间并 `battle_join`
- 持久化：战绩/段位落库（Handler 构造函数注入仓储，架构已支持）

## 排期建议

| 阶段 | 内容 | 预估工作量 | 状态 |
|---|---|---|---|
| 1 | 攻击距离判定 + 视野距离(AOI) | 0.5 天 | ✅ 已完成 |
| 2 | AOI 区域广播 | 1 天 | 核心已随阶段1完成，剩可选项 |
| 3 | 观战模式 | 1 天 | ⬜ 未开始（全服观察者已完成） |
| 4 | 回收与动态开房 | 1 天 | ⬜ 未开始 |
| 5 | 匹配与认证 | 2-3 天 | ⬜ 未开始，依赖外部账号/存储决策 |

原则：每阶段完成 = 新测试 PASS + 既有四套回归（movement/battle/watch/ws_bench）全绿 + dev-log 更新。
**下一步推荐：阶段 3 观战模式。**
