import type { GameState, LogEntry, RoomInfo } from "./state";

const MAX_LOG = 120;

function $(id: string): HTMLElement {
  const el = document.getElementById(id);
  if (!el) throw new Error(`缺少元素 #${id}`);
  return el;
}

export class Hud {
  private readonly roomList = $("roomlist");
  private readonly logLines = $("loglines");
  private readonly detailTitle = $("detailTitle");
  private readonly detailBody = $("detailBody");
  private selected: number | null = null;
  private roomItems = new Map<number, HTMLElement>();
  private roomListBuilt = false;
  // 已写入 DOM 的房间列表状态：仅在值变化时才重写，避免每秒 128 次 innerHTML 重建
  private readonly roomShown = new Map<number, { members: number; battling: boolean; active: boolean }>();
  private lastDetailTitle = "";
  private lastDetailHtml = "";

  constructor(private readonly state: GameState) {}

  setConnState(connected: boolean): void {
    $("conn").className = connected ? "ok" : "";
    $("connText").textContent = connected ? "已连接（观察模式）" : "连接断开，重连中…";
  }

  setSelected(roomId: number | null): void {
    this.selected = roomId;
    for (const [id, el] of this.roomItems) {
      const active = id === roomId;
      el.classList.toggle("active", active);
      const shown = this.roomShown.get(id);
      if (shown) shown.active = active;
    }
    this.refreshDetail();
  }

  appendLog(entry: LogEntry): void {
    const div = document.createElement("div");
    if (entry.cls) div.className = entry.cls;
    div.textContent = entry.text;
    this.logLines.appendChild(div);
    while (this.logLines.childElementCount > MAX_LOG) this.logLines.firstElementChild?.remove();
    this.logLines.scrollTop = this.logLines.scrollHeight;
  }

  /** 低频刷新（每 ~1s）：统计数字、房间列表、详情面板。 */
  refresh(): void {
    this.setText("stRooms", String(this.state.roomCount || "-"));
    this.setText("stMembers", String(this.state.totalMembers));
    this.setText("stBattles", String(this.state.battlingCount()));
    this.setText("stPlayers", String(this.state.players.size));
    this.refreshRoomList();
    this.refreshDetail();
  }

  private setText(id: string, value: string): void {
    const el = $(id);
    if (el.textContent !== value) el.textContent = value;
  }

  private refreshRoomList(): void {
    if (!this.roomListBuilt && this.state.roomCount > 0) {
      const frag = document.createDocumentFragment();
      for (let i = 0; i < this.state.roomCount; i++) {
        const el = document.createElement("div");
        el.className = "room-item";
        el.dataset.roomId = String(i);
        frag.appendChild(el);
        this.roomItems.set(i, el);
      }
      this.roomList.appendChild(frag);
      this.roomListBuilt = true;
    }
    for (const [id, el] of this.roomItems) {
      const r: RoomInfo | undefined = this.state.rooms.get(id);
      const members = r?.members ?? 0;
      const battling = r?.battling ?? false;
      const active = id === this.selected;
      const shown = this.roomShown.get(id);
      if (shown && shown.members === members && shown.battling === battling && shown.active === active) {
        continue; // 无变化：跳过 DOM 写入
      }
      this.roomShown.set(id, { members, battling, active });
      el.innerHTML = `<span>#${id}</span><span>${battling ? '<span class="battle">⚔</span> ' : ""}${members}人</span>`;
      el.classList.toggle("has-members", members > 0);
      el.classList.toggle("active", active);
    }
  }

  private refreshDetail(): void {
    const id = this.selected;
    if (id === null) {
      this.setDetail("未选中房间（点击左侧列表加载）", "");
      return;
    }
    const r = this.state.rooms.get(id);
    const title = `房间 #${id}${r?.battling ? " · ⚔ 对战中" : ""} · ${r?.members ?? 0} 人在线`;

    const players = [...this.state.players.values()].filter((p) => p.roomId === id);
    if (players.length === 0) {
      this.setDetail(title, `<div style="color:#66788f">暂无活跃玩家（有移动/对战行为才显示）</div>`);
      return;
    }
    players.sort((a, b) => (a.team ?? "~").localeCompare(b.team ?? "~") || a.id.localeCompare(b.id));
    const rows = players
      .map((p) => {
        const team = p.team ? `<span class="tag tag-${p.team.toLowerCase()}">${p.team}</span>` : "-";
        const cls = p.alive ? "" : ' class="dead"';
        return `<tr${cls}><td>${p.id}</td><td>${team}</td><td>${p.alive ? p.hp : "✝"}</td><td>${p.x.toFixed(0)},${p.y.toFixed(0)}</td></tr>`;
      })
      .join("");
    this.setDetail(title, `<table><tr><th>玩家</th><th>队</th><th>HP</th><th>坐标</th></tr>${rows}</table>`);
  }

  /** 仅在内容变化时写 DOM（详情面板每秒都会重建字符串，未变化则跳过）。 */
  private setDetail(title: string, html: string): void {
    if (title !== this.lastDetailTitle) {
      this.detailTitle.textContent = title;
      this.lastDetailTitle = title;
    }
    if (html !== this.lastDetailHtml) {
      this.detailBody.innerHTML = html;
      this.lastDetailHtml = html;
    }
  }
}

export function bindRoomListClick(onSelect: (roomId: number | null) => void): void {
  $("roomlist").addEventListener("click", (e) => {
    const item = (e.target as HTMLElement).closest(".room-item") as HTMLElement | null;
    if (item?.dataset.roomId === undefined) return;
    // 再点已选中项 = 取消预览
    onSelect(item.classList.contains("active") ? null : Number(item.dataset.roomId));
  });
}
