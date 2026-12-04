# test-server

基于 .NET 10 的可扩展游戏服务器：YAML 配置驱动、WebSocket 房间通信、玩家移动（含 AOI 视野）、5v5 对战、全局观察者通道。

```
FieldServer/   服务器（.NET 10，rooms.yaml 配置驱动）
dashboard/     3D 实时监控台（Vite + TS + Three.js）
tests/         Python 回归/压测脚本（venv + websockets）
docs/          开发记录与路线图（dev-log.md / roadmap.md）
```

## 快速开始

```bash
dotnet build FieldServer -c Release
dotnet FieldServer/bin/Release/net10.0/FieldServer.dll --urls http://127.0.0.1:5000

venv/bin/python tests/movement_test.py     # 移动（含视野 AOI）
venv/bin/python tests/battle_test.py       # 5v5 对战
venv/bin/python tests/watch_test.py        # 观察者通道
venv/bin/python tests/ratelimit_test.py    # 限流与消息约束
venv/bin/python tests/ws_bench.py          # 128 房间压测

cd dashboard && npm install && npm run dev  # 监控台 http://localhost:5173
```

调试端点：`GET /rooms`、`GET /battles/{roomId}`、`GET /movement/{roomId}`。

详细设计、协议与踩坑记录见 [docs/dev-log.md](docs/dev-log.md)，后续计划见 [docs/roadmap.md](docs/roadmap.md)。
