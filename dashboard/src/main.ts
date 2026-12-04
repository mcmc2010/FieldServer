import { connectWatcher, fetchMovement, fetchRooms } from "./net";
import { GameState } from "./state";
import { SceneManager } from "./scene";
import { Hud, bindRoomListClick } from "./hud";

const state = new GameState();
const scene = new SceneManager(document.getElementById("canvaswrap")!);
const hud = new Hud(state);

// 场景选择变化（点击空地/ESC/列表）→ 同步 HUD，并懒加载该房间位置快照
scene.setSelectHandler((roomId) => {
  hud.setSelected(roomId);
  if (roomId === null) {
    state.selectRoom(null);
    return;
  }
  // 竞态防护：快照返回时若已切换到别的房间则丢弃
  void fetchMovement(roomId).then((snap) => {
    if (scene.selectedRoom === roomId) {
      state.selectRoom(roomId, snap?.players ?? []);
    }
  });
});
bindRoomListClick((roomId) => scene.selectRoom(roomId));

// 观察者事件流：驱动状态（按选中房间过滤）、特效、日志
connectWatcher(
  (msg) => {
    const { log, fx } = state.apply(msg);
    if (log) hud.appendLog(log);
    if (fx?.attack) scene.addAttackLine(fx.attack.from, fx.attack.to);
  },
  (connected) => hud.setConnState(connected),
);

// 成员数轮询（每 3s）：房间列表人数与在线总数的权威来源
async function pollRooms(): Promise<void> {
  const snap = await fetchRooms();
  if (snap) {
    state.applyRoomsSnapshot(
      snap.roomCount,
      snap.totalMembers,
      new Map(snap.rooms.map((r) => [r.id, r.memberCount])),
    );
  }
}
void pollRooms();
setInterval(() => void pollRooms(), 3000);

// 低频 HUD 刷新
setInterval(() => {
  state.prune();
  hud.refresh();
}, 1000);

// 渲染循环
let last = performance.now();
function frame(now: number): void {
  const dt = Math.min(0.1, (now - last) / 1000);
  last = now;
  scene.syncPlayers(state.players);
  scene.tick(dt);
  requestAnimationFrame(frame);
}
requestAnimationFrame(frame);
