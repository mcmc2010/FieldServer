import * as THREE from "three";
import type { PlayerInfo } from "./state";

export const FIELD_SIZE = 100; // 与 rooms.yaml Movement.FieldWidth/Height 一致
const SCALE = 0.12; // 场地单位 → 场景单位（房间地块 12×12）
const TILE = FIELD_SIZE * SCALE;

const COLOR_FLOOR = new THREE.Color("#141b2a");
const COLOR_GRID = new THREE.Color("#2b3a5c");
const COLOR_GRID_CENTER = new THREE.Color("#3a4d78");
const COLOR_TEAM_A = new THREE.Color("#4da3ff");
const COLOR_TEAM_B = new THREE.Color("#ff5a4d");
const COLOR_NO_TEAM = new THREE.Color("#9aa7bd");
const COLOR_DEAD = new THREE.Color("#3a4150");

// 玩家几何体全房间共享（只创建一次）；材质因血量/队伍着色各不相同，仍为每玩家独立
const BODY_GEOMETRY = new THREE.CapsuleGeometry(0.3, 0.7, 4, 12);
const RING_GEOMETRY = new THREE.TorusGeometry(0.45, 0.06, 8, 24);

interface AttackLine {
  line: THREE.Line;
  ttl: number;
}

/**
 * 单房间 3D 顶视图。
 * 未选中房间时只渲染暗色中立背景与空场景（无网格），
 * 选中后显示该房间的场地网格、边界与其中玩家；切换房间即清空重建。
 */
export class SceneManager {
  private readonly renderer: THREE.WebGLRenderer;
  private readonly scene: THREE.Scene;
  private readonly camera: THREE.PerspectiveCamera;

  private readonly roomGroup = new THREE.Group(); // 选中房间的网格/边界
  private readonly entityGroup = new THREE.Group(); // 玩家 + 攻击线
  private readonly players = new Map<string, THREE.Group>();
  private readonly attackLines: AttackLine[] = [];

  private selected: number | null = null;
  private onSelect: (roomId: number | null) => void = () => {};

  // 相机轨道（固定看向房间中心，可小角度旋转/缩放）
  private theta = -Math.PI / 2;
  private phi = 0.62; // 俯视
  private radius = 20;

  constructor(container: HTMLElement) {
    this.renderer = new THREE.WebGLRenderer({ antialias: true });
    this.renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
    container.appendChild(this.renderer.domElement);

    this.scene = new THREE.Scene();
    this.scene.background = new THREE.Color("#0b0e14"); // 中立背景：未选中时全场景只有它

    this.camera = new THREE.PerspectiveCamera(50, 1, 0.1, 500);

    this.scene.add(new THREE.AmbientLight(0xffffff, 0.55));
    const dir = new THREE.DirectionalLight(0xffffff, 1.1);
    dir.position.set(30, 60, 20);
    this.scene.add(dir);

    this.scene.add(this.roomGroup, this.entityGroup);
    this.buildRoomShell();

    this.bindInput();

    // 画布尺寸跟随容器（右侧视口 = 窗口减去左侧栏）
    const resize = () => {
      const w = container.clientWidth;
      const h = container.clientHeight;
      this.camera.aspect = w / h;
      this.camera.updateProjectionMatrix();
      this.renderer.setSize(w, h);
    };
    resize();
    addEventListener("resize", resize);
  }

  setSelectHandler(cb: (roomId: number | null) => void): void {
    this.onSelect = cb;
  }

  get selectedRoom(): number | null {
    return this.selected;
  }

  /** 选中/取消房间：进入才显示场地，切换/清空则移除全部实体。 */
  selectRoom(roomId: number | null): void {
    this.selected = roomId;
    this.clearEntities();
    this.roomGroup.visible = roomId !== null;
    this.radius = 20;
    this.theta = -Math.PI / 2;
    this.onSelect(roomId);
  }

  /** 清空预览中的玩家与特效（换房/取消选中时调用，不触发 onSelect）。 */
  clearEntities(): void {
    for (const mesh of this.players.values()) this.disposePlayerMesh(mesh);
    this.players.clear();
    for (const al of this.attackLines) {
      this.entityGroup.remove(al.line);
      al.line.geometry.dispose();
      (al.line.material as THREE.Material).dispose();
    }
    this.attackLines.length = 0;
  }

  /** 移除玩家实体并释放其材质（几何体为共享常量，不释放）。 */
  private disposePlayerMesh(group: THREE.Group): void {
    this.entityGroup.remove(group);
    for (const child of group.children) {
      const material = (child as THREE.Mesh).material;
      if (material) (material as THREE.Material).dispose();
    }
  }

  /** 同步玩家实体：新建/更新/删除，位置平滑插值。 */
  syncPlayers(players: Map<string, PlayerInfo>): void {
    for (const [id, mesh] of this.players) {
      if (!players.has(id)) {
        this.disposePlayerMesh(mesh);
        this.players.delete(id);
      }
    }
    for (const p of players.values()) {
      let mesh = this.players.get(p.id);
      if (!mesh) {
        mesh = this.buildPlayerMesh();
        this.players.set(p.id, mesh);
        this.entityGroup.add(mesh);
        const pos = fieldToWorld(p.x, p.y);
        mesh.position.set(pos.x, mesh.position.y, pos.z);
      }
      mesh.userData.target = fieldToWorld(p.x, p.y);

      const body = mesh.children[0] as THREE.Mesh<THREE.CapsuleGeometry, THREE.MeshStandardMaterial>;
      const ring = mesh.children[1] as THREE.Mesh<THREE.TorusGeometry, THREE.MeshBasicMaterial>;
      const color = !p.alive ? COLOR_DEAD : p.team === "A" ? COLOR_TEAM_A : p.team === "B" ? COLOR_TEAM_B : COLOR_NO_TEAM;
      const dim = p.alive ? 0.45 + 0.55 * (p.hp / 100) : 1;
      body.material.color.copy(color).multiplyScalar(dim);
      ring.material.color.copy(p.team === "A" ? COLOR_TEAM_A : p.team === "B" ? COLOR_TEAM_B : COLOR_NO_TEAM);
      ring.visible = p.team !== null;
      body.rotation.z = p.alive ? 0 : Math.PI / 2;
    }
  }

  addAttackLine(from: { x: number; y: number }, to: { x: number; y: number }): void {
    const a = fieldToWorld(from.x, from.y).setY(1);
    const b = fieldToWorld(to.x, to.y).setY(1);
    const geo = new THREE.BufferGeometry().setFromPoints([a, b]);
    const mat = new THREE.LineBasicMaterial({ color: 0xffd54d, transparent: true, opacity: 1 });
    const line = new THREE.Line(geo, mat);
    this.entityGroup.add(line);
    this.attackLines.push({ line, ttl: 0.5 });
  }

  /** 每帧：相机阻尼、玩家位置插值、攻击线淡出。 */
  tick(dt: number): void {
    const k = 1 - Math.exp(-dt * 5);

    const sp = Math.sin(this.phi);
    this.camera.position.set(
      this.radius * sp * Math.cos(this.theta),
      this.radius * Math.cos(this.phi),
      this.radius * sp * Math.sin(this.theta),
    );
    this.camera.lookAt(0, 0, 0);

    for (const mesh of this.players.values()) {
      const t = mesh.userData.target as THREE.Vector3 | undefined;
      if (!t) continue;
      mesh.position.x += (t.x - mesh.position.x) * k;
      mesh.position.z += (t.z - mesh.position.z) * k;
    }

    for (let i = this.attackLines.length - 1; i >= 0; i--) {
      const al = this.attackLines[i];
      al.ttl -= dt;
      const mat = al.line.material as THREE.LineBasicMaterial;
      mat.opacity = Math.max(0, al.ttl / 0.5);
      if (al.ttl <= 0) {
        this.entityGroup.remove(al.line);
        al.line.geometry.dispose();
        mat.dispose();
        this.attackLines.splice(i, 1);
      }
    }

    this.renderer.render(this.scene, this.camera);
  }

  /** 场地网格 + 边界框（选中时才 visible）。 */
  private buildRoomShell(): void {
    const floor = new THREE.Mesh(
      new THREE.BoxGeometry(TILE, 0.12, TILE),
      new THREE.MeshStandardMaterial({ color: COLOR_FLOOR }),
    );
    floor.position.y = -0.06;

    const grid = new THREE.GridHelper(TILE, 10, COLOR_GRID_CENTER, COLOR_GRID);
    grid.position.y = 0.01;

    const border = new THREE.LineSegments(
      new THREE.EdgesGeometry(new THREE.BoxGeometry(TILE + 0.15, 0.16, TILE + 0.15)),
      new THREE.LineBasicMaterial({ color: 0x6fb3ff }),
    );

    this.roomGroup.add(floor, grid, border);
    this.roomGroup.visible = false;
  }

  private buildPlayerMesh(): THREE.Group {
    const group = new THREE.Group();
    const body = new THREE.Mesh(
      BODY_GEOMETRY,
      new THREE.MeshStandardMaterial({ color: COLOR_NO_TEAM.clone() }),
    );
    body.position.y = 0.8;
    const ring = new THREE.Mesh(
      RING_GEOMETRY,
      new THREE.MeshBasicMaterial({ color: COLOR_NO_TEAM.clone() }),
    );
    ring.rotation.x = -Math.PI / 2;
    ring.position.y = 0.05;
    ring.visible = false;
    group.add(body, ring);
    return group;
  }

  private bindInput(): void {
    const el = this.renderer.domElement;
    let dragging = false;
    let moved = 0;
    let lastX = 0;
    let lastY = 0;

    el.addEventListener("pointerdown", (e) => {
      dragging = true;
      moved = 0;
      lastX = e.clientX;
      lastY = e.clientY;
      el.setPointerCapture(e.pointerId);
    });
    el.addEventListener("pointermove", (e) => {
      if (!dragging) return;
      const dx = e.clientX - lastX;
      const dy = e.clientY - lastY;
      lastX = e.clientX;
      lastY = e.clientY;
      moved += Math.abs(dx) + Math.abs(dy);
      this.theta -= dx * 0.005;
      this.phi = THREE.MathUtils.clamp(this.phi - dy * 0.005, 0.25, 1.45);
    });
    el.addEventListener("pointerup", (e) => {
      dragging = false;
      if (moved < 6 && this.selected !== null) this.selectRoom(null); // 点击空地：取消选中回到中立画面
    });
    el.addEventListener("wheel", (e) => {
      e.preventDefault();
      this.radius = THREE.MathUtils.clamp(this.radius * (1 + e.deltaY * 0.001), 12, 40);
    }, { passive: false });
    addEventListener("keydown", (e) => {
      if (e.key === "Escape") this.selectRoom(null);
    });
  }
}

function fieldToWorld(fx: number, fy: number): THREE.Vector3 {
  return new THREE.Vector3(-TILE / 2 + fx * SCALE, 0, -TILE / 2 + fy * SCALE);
}
