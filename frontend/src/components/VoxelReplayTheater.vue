<template>
  <div class="theater">
    <div class="stage-frame theater-stage">
      <div ref="canvasHost" class="theater-canvas"></div>
      <div class="theater-hud-top">
        <span class="pill" style="background: rgba(255,255,255,0.9); color: #181818;">
          {{ replay.map_name }} · {{ replay.mode }}
        </span>
        <span v-if="currentHud.time_left !== undefined" class="pill mono num" style="background: rgba(255,255,255,0.9); color: #181818;">
          {{ currentHud.time_left }}s
        </span>
        <span v-if="currentHud.alive !== undefined" class="pill num" style="background: rgba(255,255,255,0.9); color: #181818;">
          存活 {{ currentHud.alive }}
        </span>
        <span v-if="currentHud.score !== undefined" class="pill mono num" style="background: rgba(255,255,255,0.9); color: #181818;">
          得分 {{ currentHud.score }}
        </span>
        <span v-if="currentHud.status" class="pill" style="background: rgba(255,255,255,0.9); color: #181818;">
          {{ currentHud.status }}
        </span>
      </div>
      <div v-if="!live" class="theater-cam-btns">
        <button class="btn btn-sm" @click="setCameraPreset('iso')">等距视角</button>
        <button class="btn btn-sm" @click="setCameraPreset('side')">侧视视角</button>
        <button class="btn btn-sm" @click="setCameraPreset('top')">俯视视角</button>
      </div>
    </div>

    <div v-if="!live" class="theater-controls">
      <div class="scrubber-wrap">
        <div class="event-markers">
          <span
            v-for="(ev, idx) in markerEvents"
            :key="idx"
            class="marker"
            :class="`marker--${ev.kind}`"
            :style="{ left: `${(ev.t / Math.max(1, totalFrames - 1)) * 100}%` }"
            :title="ev.text"
          ></span>
        </div>
        <input
          type="range"
          min="0"
          :max="Math.max(0, totalFrames - 1)"
          step="1"
          :value="currentTick"
          @input="onScrub"
          class="scrubber"
        />
      </div>

      <div class="controls-bar">
        <div class="controls-group">
          <button class="btn btn-primary btn-sm" @click="togglePlay">
            {{ playing ? "暂停" : "播放" }}
          </button>
          <button class="btn btn-sm" @click="stepBy(-1)">上一帧</button>
          <button class="btn btn-sm" @click="stepBy(1)">下一帧</button>
          <button class="btn btn-sm" @click="seekTo(0)">重播</button>
        </div>

        <div class="segmented">
          <button v-for="sp in [0.5, 1, 2]" :key="sp" :class="{ active: speed === sp }" @click="speed = sp">
            {{ sp }}×
          </button>
        </div>

        <span class="mono num tick-readout">
          帧 {{ currentTick }} / {{ Math.max(0, totalFrames - 1) }}
        </span>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import { RoomEnvironment } from "three/examples/jsm/environments/RoomEnvironment.js";
import { pointerOnGround, type GroundPoint } from "../lib/boomerangAim";
import {
  buildPropMesh,
  buildVoxelAvatar,
  type RiggedVoxelAvatar,
  type VoxelModelData,
} from "../lib/voxelBuilder";

const props = defineProps<{
  replay: any;
  voxelModels: Record<string, VoxelModelData>;
  live?: boolean;
  aimGuide?: { seat: number; target: GroundPoint } | null;
}>();

const emit = defineEmits<{
  (e: "tick-change", tick: number): void;
}>();

const canvasHost = ref<HTMLDivElement | null>(null);
const playing = ref(true);
const speed = ref(1);
const currentTick = ref(0);

const totalFrames = computed(() => (props.replay?.frames || []).length);
const currentHud = computed(() => {
  const f = props.replay?.frames?.[currentTick.value];
  return f?.hud || {};
});
const markerEvents = computed(() =>
  (props.replay?.events || []).filter((e: any) => e.kind === "death" || e.kind === "collapse")
);

let renderer: THREE.WebGLRenderer | null = null;
let scene: THREE.Scene | null = null;
let camera: THREE.PerspectiveCamera | null = null;
let controls: OrbitControls | null = null;
let aimArrow: THREE.ArrowHelper | null = null;
const aimDirection = new THREE.Vector3();
let rafId = 0;
let playhead = 0;
let lastTimestamp = 0;

// Dynamic scene collections
interface TileRec {
  mesh: THREE.Mesh;
  wave: number;
  baseY: number;
  isWall: boolean;
  origColor: number;
  curColor: number;
  curDy: number;
}
const tileMeshes: TileRec[] = [];
const tileGridMap = new Map<string, TileRec>();
let lastTileUpdateTick = -1;
const avatarMap = new Map<number, { rig: RiggedVoxelAvatar; ring: THREE.Mesh }>();
const propMap = new Map<string, { group: THREE.Group; trail: THREE.Line; pts: THREE.Vector3[] }>();
let fxGroup = new THREE.Group();
let beamGroup = new THREE.Group();
let jointGroup = new THREE.Group();
const beamPool: THREE.Mesh[] = [];
const jointPool: THREE.Mesh[] = [];
const unitBeamGeom = new THREE.CylinderGeometry(1, 1, 1, 10);
const jointGeom = new THREE.SphereGeometry(0.11, 10, 8);
const jointMat = new THREE.MeshStandardMaterial({ color: "#3A3F46", roughness: 0.35, metalness: 0.65 });
let waterMesh: THREE.Mesh | null = null;
let waterBaseZ: Float32Array | null = null;
const UP_Y = new THREE.Vector3(0, 1, 0);
const STRESS_LOW = new THREE.Color("#16A34A");
const STRESS_MID = new THREE.Color("#F59E0B");
const STRESS_HIGH = new THREE.Color("#DC2626");
const tmpV0 = new THREE.Vector3();
const tmpV1 = new THREE.Vector3();
const tmpDir = new THREE.Vector3();
const tmpMid = new THREE.Vector3();
let worldCenter = new THREE.Vector3(9, 0, 6);

function stressToColor(stress: number, out: THREE.Color): THREE.Color {
  const s = Math.max(0, Math.min(1, stress));
  if (s <= 0.5) return out.copy(STRESS_LOW).lerp(STRESS_MID, s * 2);
  return out.copy(STRESS_MID).lerp(STRESS_HIGH, (s - 0.5) * 2);
}

function lerpAngle(a: number, b: number, alpha: number): number {
  let d = ((b - a + Math.PI) % (2 * Math.PI)) - Math.PI;
  if (d < -Math.PI) d += 2 * Math.PI;
  return a + d * alpha;
}

function makeFallbackVoxel(color: string): VoxelModelData {
  const body: [number, number, number, string][] = [];
  for (let x = -2; x <= 1; x++) for (let y = -1; y <= 1; y++) for (let z = 3; z <= 5; z++) body.push([x, y, z, color]);
  const head: [number, number, number, string][] = [];
  for (let x = -3; x <= 2; x++) for (let y = -2; y <= 2; y++) for (let z = 6; z <= 10; z++) head.push([x, y, z, y === -2 ? "#FFDCC2" : color]);
  return {
    unit: 0.07,
    scale: 1.0,
    parts: {
      body: { pivot: [0, 0, 0], voxels: body },
      head: { pivot: [0, 0.5, 6], voxels: head },
      footA: { pivot: [1.5, 0.5, 3], voxels: [[1, 0, 0, "#1E2228"], [1, 0, 1, "#1E2228"], [1, 0, 2, "#FFDCC2"]] },
      footB: { pivot: [-1.5, 0.5, 3], voxels: [[-2, 0, 0, "#1E2228"], [-2, 0, 1, "#1E2228"], [-2, 0, 2, "#FFDCC2"]] },
      armA: { pivot: [2.5, 0.5, 5.5], voxels: [[2, 0, 3, "#FFDCC2"], [2, 0, 4, color], [2, 0, 5, color]] },
      armB: { pivot: [-2.5, 0.5, 5.5], voxels: [[-3, 0, 3, "#FFDCC2"], [-3, 0, 4, color], [-3, 0, 5, color]] },
    },
  };
}

function buildSkyDome(skyHex: string): { dome: THREE.Mesh; horizon: THREE.Color } {
  const base = new THREE.Color(skyHex || "#A8D4F5");
  const top = base.clone().multiplyScalar(0.55).lerp(new THREE.Color("#1E5AB6"), 0.55);
  const horizon = base.clone().lerp(new THREE.Color("#E8F3FC"), 0.35);
  const mat = new THREE.ShaderMaterial({
    side: THREE.BackSide,
    depthWrite: false,
    uniforms: {
      uTop: { value: top },
      uMid: { value: base },
      uHor: { value: horizon },
    },
    vertexShader: `varying vec3 vWorldPos; void main(){ vec4 wp = modelMatrix * vec4(position, 1.0); vWorldPos = wp.xyz; gl_Position = projectionMatrix * viewMatrix * wp; }`,
    fragmentShader: `uniform vec3 uTop; uniform vec3 uMid; uniform vec3 uHor; varying vec3 vWorldPos;
      void main(){
        float h = clamp(normalize(vWorldPos).y, 0.0, 1.0);
        vec3 c = mix(uHor, uMid, smoothstep(0.0, 0.28, h));
        c = mix(c, uTop, smoothstep(0.24, 0.85, h));
        gl_FragColor = vec4(c, 1.0);
      }`,
  });
  return { dome: new THREE.Mesh(new THREE.SphereGeometry(140, 28, 16), mat), horizon };
}

function buildWorld() {
  if (!scene || !props.replay) return;
  const world = props.replay.world;
  const { dome, horizon } = buildSkyDome(world.sky_color || "#8EC5F0");
  scene.background = horizon;
  scene.fog = new THREE.FogExp2(horizon.getHex(), 0.0085);

  propMap.clear();
  beamPool.length = 0;
  jointPool.length = 0;
  fxGroup = new THREE.Group();
  beamGroup = new THREE.Group();
  jointGroup = new THREE.Group();
  waterMesh = null;
  waterBaseZ = null;

  const W = world.width || 18;
  const D = world.depth || 12;
  const H = world.height || 0;
  const defaultCam: "iso" | "top" | "side" =
    world.default_camera === "side" || world.default_camera === "top" ? world.default_camera : "iso";
  const centerY = defaultCam === "side" ? (H > 0 ? H * 0.42 : 2.5) : (H > 0 ? H * 0.25 : 0);
  worldCenter.set(W / 2, centerY, D / 2);
  dome.position.set(W / 2, 0, D / 2);
  scene.add(dome);

  // Stylized multi-layer rippling water + deep seabed underneath pits (optional)
  if (world.show_water !== false) {
    const wy = world.pit_y !== undefined ? world.pit_y : -1.55;
    const deepBed = new THREE.Mesh(
      new THREE.PlaneGeometry(W + 120, D + 120),
      new THREE.MeshStandardMaterial({ color: "#12344D", roughness: 0.95, metalness: 0.0 })
    );
    deepBed.rotation.x = -Math.PI / 2;
    deepBed.position.set(W / 2, wy - 0.85, D / 2);
    scene.add(deepBed);

    const wGeom = new THREE.PlaneGeometry(W + 90, D + 90, 44, 44);
    const posAttr = wGeom.attributes.position as THREE.BufferAttribute;
    waterBaseZ = new Float32Array(posAttr.count);
    for (let i = 0; i < posAttr.count; i++) {
      waterBaseZ[i] = posAttr.getZ(i);
    }
    const wMat = new THREE.MeshStandardMaterial({
      color: world.pit_color || "#266694",
      roughness: 0.18,
      metalness: 0.26,
      flatShading: true,
      transparent: true,
      opacity: 0.86,
    });
    waterMesh = new THREE.Mesh(wGeom, wMat);
    waterMesh.rotation.x = -Math.PI / 2;
    waterMesh.position.set(W / 2, wy, D / 2);
    waterMesh.receiveShadow = true;
    scene.add(waterMesh);
  }

  // Build voxel grid tiles with diorama earth skirts so pits reveal carved cliff sides!
  tileMeshes.length = 0;
  tileGridMap.clear();
  lastTileUpdateTick = -1;
  const grid = world.grid;
  if (grid && Array.isArray(grid.cells)) {
    const cs = world.cell_size || 0.5;
    const floorGeom = new THREE.BoxGeometry(cs * 0.985, 0.24, cs * 0.985);
    const skirtGeom = new THREE.BoxGeometry(cs * 0.99, 1.35, cs * 0.99);
    const wallGeom = new THREE.BoxGeometry(cs * 0.98, 1.08, cs * 0.98);
    const grassGeom = new THREE.BoxGeometry(cs * 0.9, 0.34, cs * 0.9);

    const cFloorA = new THREE.Color(world.floor_color || "#8BBF5A").getHex();
    const cFloorB = new THREE.Color(world.floor_alt || world.floor_color || "#81B650").getHex();
    const cSkirt = new THREE.Color(world.cliff_color || "#9A7A58").getHex();
    const cWall = new THREE.Color(world.wall_color || "#D8C29C").getHex();
    const cGrass = new THREE.Color(world.grass_color || "#4A944A").getHex();

    for (let gy = 0; gy < grid.ny; gy++) {
      for (let gx = 0; gx < grid.nx; gx++) {
        const cell = grid.cells[gy][gx];
        if (cell === 2) continue; // Pit = empty void over water
        const wave = grid.collapse_waves?.[gy]?.[gx] ?? -1;
        const wx = (gx + 0.5) * cs;
        const wz = (gy + 0.5) * cs;

        const baseCol = (gx + gy) % 2 === 0 ? cFloorA : cFloorB;
        const mat = new THREE.MeshStandardMaterial({
          color: cell === 1 ? cWall : baseCol,
          roughness: cell === 1 ? 0.76 : 0.82,
          metalness: 0.03,
        });
        const mesh = new THREE.Mesh(cell === 1 ? wallGeom : floorGeom, mat);
        const baseY = cell === 1 ? 0.42 : -0.12;
        mesh.position.set(wx, baseY, wz);
        mesh.receiveShadow = true;
        if (cell === 1) mesh.castShadow = true;
        scene.add(mesh);
        const origHex = cell === 1 ? cWall : baseCol;
        const rec: TileRec = { mesh, wave, baseY, isWall: cell === 1, origColor: origHex, curColor: origHex, curDy: 0 };
        tileMeshes.push(rec);
        tileGridMap.set(`${gx},${gy}`, rec);

        // Earth/rock cliff foundation beneath each tile
        const skirtMat = new THREE.MeshStandardMaterial({ color: cSkirt, roughness: 0.9, metalness: 0.0 });
        const skirtMesh = new THREE.Mesh(skirtGeom, skirtMat);
        skirtMesh.position.set(wx, -0.92, wz);
        skirtMesh.receiveShadow = true;
        scene.add(skirtMesh);
        tileMeshes.push({ mesh: skirtMesh, wave, baseY: -0.92, isWall: false, origColor: cSkirt, curColor: cSkirt, curDy: 0 });

        if (cell === 3) {
          const gMat = new THREE.MeshStandardMaterial({
            color: cGrass,
            roughness: 0.86,
            metalness: 0.0,
            transparent: true,
            opacity: 0.88,
          });
          const gMesh = new THREE.Mesh(grassGeom, gMat);
          gMesh.position.set(wx, 0.17, wz);
          gMesh.castShadow = true;
          gMesh.receiveShadow = true;
          scene.add(gMesh);
          tileMeshes.push({ mesh: gMesh, wave, baseY: 0.17, isWall: false, origColor: cGrass, curColor: cGrass, curDy: 0 });
        }
      }
    }
  }

  // Build arbitrary static 3D blocks (cliffs, bridge piers, ramps, walls) with PBR materials
  if (Array.isArray(world.custom_blocks)) {
    const defaultBlkCol = world.wall_color || "#8B95A5";
    for (const blk of world.custom_blocks) {
      let x = 0, y = 0, z = 0, w = 1, h = 1, d = 1, col = defaultBlkCol, roughness = 0.78, metalness = 0.04;
      if (Array.isArray(blk)) {
        [x, y, z, w, h, d] = blk;
        col = blk[6] || defaultBlkCol;
      } else if (blk && typeof blk === "object") {
        x = blk.x; y = blk.y; z = blk.z;
        w = blk.w; h = blk.h; d = blk.d;
        col = blk.color || defaultBlkCol;
        if (blk.material === "steel" || blk.material === "metal") { roughness = 0.34; metalness = 0.55; }
        else if (blk.material === "asphalt") { roughness = 0.9; metalness = 0.02; }
        else if (blk.material === "rock") { roughness = 0.88; metalness = 0.02; }
        else if (blk.material === "grass") { roughness = 0.85; metalness = 0.0; }
      }
      const mesh = new THREE.Mesh(
        new THREE.BoxGeometry(w, h, d),
        new THREE.MeshStandardMaterial({ color: col, roughness, metalness })
      );
      mesh.position.set(x, y, z);
      mesh.castShadow = true;
      mesh.receiveShadow = true;
      scene.add(mesh);
    }
  }

  // Build actors from actors_meta + bundled voxelModels (may be empty for engineering/physics arenas)
  avatarMap.clear();
  for (const meta of props.replay.actors_meta || []) {
    const vdata = props.voxelModels?.[meta.voxel_slug] || makeFallbackVoxel(meta.color || "#0F62FE");
    const rig = buildVoxelAvatar(vdata, 1.05);
    scene.add(rig.root);

    const ring = new THREE.Mesh(
      new THREE.RingGeometry(0.36, 0.45, 28),
      new THREE.MeshBasicMaterial({ color: meta.color || "#0F62FE", side: THREE.DoubleSide, transparent: true, opacity: 0.85 })
    );
    ring.rotation.x = -Math.PI / 2;
    ring.position.y = 0.025;
    scene.add(ring);

    avatarMap.set(meta.seat, { rig, ring });
  }

  scene.add(beamGroup);
  scene.add(jointGroup);
  scene.add(fxGroup);
  setCameraPreset(defaultCam);
}

function setCameraPreset(preset: "iso" | "top" | "side") {
  if (!camera || !controls) return;
  const W = props.replay?.world?.width || 18;
  const D = props.replay?.world?.depth || 12;
  const H = props.replay?.world?.height || 8;
  const span = Math.max(W, D);
  if (preset === "top") {
    camera.position.set(worldCenter.x, worldCenter.y + span * 1.18, worldCenter.z + 0.01);
  } else if (preset === "side") {
    const spanSide = Math.max(W * 0.74, H * 1.15);
    camera.position.set(worldCenter.x, worldCenter.y + spanSide * 0.06, worldCenter.z + spanSide * 1.35);
  } else {
    camera.position.set(worldCenter.x, worldCenter.y + span * 0.82, worldCenter.z + span * 0.72);
  }
  controls.target.copy(worldCenter);
  controls.update();
}

function renderFrameAt(head: number, elapsedSec: number) {
  const frames = props.replay?.frames || [];
  if (!frames.length || !scene) return;
  const maxIdx = frames.length - 1;
  const clamped = Math.max(0, Math.min(maxIdx, head));
  const i0 = Math.floor(clamped);
  const i1 = Math.min(maxIdx, i0 + 1);
  const alpha = clamped - i0;

  const f0 = frames[i0];
  const f1 = frames[i1];

  if (currentTick.value !== i0) {
    currentTick.value = i0;
    emit("tick-change", i0);
  }

  // 1. Update dynamic tile colors/heights (`frame.tile_updates` for land/tron/grid arenas)
  if (tileGridMap.size > 0 && i0 !== lastTileUpdateTick) {
    let startTick = lastTileUpdateTick + 1;
    if (i0 < lastTileUpdateTick) {
      // Scrubbed backward: reset all grid tiles to original colors & heights, then replay 0..i0
      for (const rec of tileGridMap.values()) {
        if (rec.curColor !== rec.origColor || rec.curDy !== 0) {
          rec.curColor = rec.origColor;
          rec.curDy = 0;
          (rec.mesh.material as THREE.MeshLambertMaterial).color.setHex(rec.origColor);
          rec.mesh.position.y = rec.baseY;
          rec.mesh.scale.y = 1;
        }
      }
      startTick = 0;
    }
    const tmpCol = new THREE.Color();
    for (let tIdx = startTick; tIdx <= i0; tIdx++) {
      const ups = frames[tIdx]?.tile_updates;
      if (!Array.isArray(ups) || !ups.length) continue;
      for (const tu of ups) {
        const gx = Array.isArray(tu) ? tu[0] : tu.gx;
        const gy = Array.isArray(tu) ? tu[1] : tu.gy;
        const col = Array.isArray(tu) ? tu[2] : tu.color;
        const dy = Array.isArray(tu) ? (tu[3] ?? 0) : (tu.dy ?? 0);
        const rec = tileGridMap.get(`${gx},${gy}`);
        if (!rec) continue;
        const hex = col ? tmpCol.set(col).getHex() : rec.origColor;
        rec.curColor = hex;
        rec.curDy = Number(dy) || 0;
        (rec.mesh.material as THREE.MeshLambertMaterial).color.setHex(hex);
        if (rec.curDy > 0) {
          const scaleY = 1 + rec.curDy / 0.45;
          rec.mesh.scale.y = scaleY;
          rec.mesh.position.y = rec.baseY + rec.curDy * 0.5;
        } else {
          rec.mesh.scale.y = 1;
          rec.mesh.position.y = rec.baseY + rec.curDy;
        }
      }
    }
    lastTileUpdateTick = i0;
  }

  // 1.5. Update terrain collapses & warning tint
  const collapsedWave = f0.collapsed_wave ?? 0;
  const warnWave = f0.warn_wave ?? -1;
  const pulse = 0.5 + 0.5 * Math.sin(elapsedSec * 14);
  for (const tile of tileMeshes) {
    if (tile.wave < 0) continue;
    const mat = tile.mesh.material as THREE.MeshLambertMaterial;
    if (tile.wave < collapsedWave) {
      tile.mesh.visible = false;
    } else {
      tile.mesh.visible = true;
      if (tile.wave === warnWave) {
        mat.color.setHex(tile.curColor).lerp(new THREE.Color("#F59E0B"), 0.35 + 0.3 * pulse);
        tile.mesh.position.y = tile.baseY - 0.04 * pulse;
      } else {
        mat.color.setHex(tile.curColor);
        tile.mesh.position.y = tile.baseY + (tile.curDy > 0 ? tile.curDy * 0.5 : tile.curDy);
      }
    }
  }

  // 2. Interpolate actors
  if (props.live) {
    for (const { rig, ring } of avatarMap.values()) {
      rig.root.visible = false;
      ring.visible = false;
    }
  }
  const actors1BySeat = new Map<number, any>();
  for (const a of f1.actors || []) actors1BySeat.set(a.seat, a);

  for (const a0 of f0.actors || []) {
    const entry = avatarMap.get(a0.seat);
    if (!entry) continue;
    const a1 = actors1BySeat.get(a0.seat) || a0;
    const x = a0.x + (a1.x - a0.x) * alpha;
    const y = a0.y + (a1.y - a0.y) * alpha;
    const z = a0.z + (a1.z - a0.z) * alpha;

    // Shortest angle interpolation for yaw
    let dyaw = ((a1.yaw - a0.yaw + Math.PI) % (2 * Math.PI)) - Math.PI;
    if (dyaw < -Math.PI) dyaw += 2 * Math.PI;
    const yaw = a0.yaw + dyaw * alpha;

    entry.rig.root.position.set(x, y, z);
    entry.rig.root.rotation.y = yaw;
    entry.rig.root.visible = y > -4.2;
    entry.rig.setFace(a0.face || "open");
    entry.rig.setStealth(Boolean(a0.stealth));
    entry.rig.applyAnim(a0.anim || "idle", elapsedSec);

    entry.ring.position.set(x, Math.max(0.025, y + 0.025), z);
    entry.ring.visible = Boolean(a0.alive);
  }

  if (aimArrow) {
    aimArrow.visible = false;
    const guide = props.aimGuide;
    const actor = guide && avatarMap.get(guide.seat);
    if (guide && actor?.ring.visible) {
      const position = actor.rig.root.position;
      aimDirection.set(guide.target.x - position.x, 0, guide.target.z - position.z);
      const distance = aimDirection.length();
      if (distance > 0.2) {
        aimArrow.visible = true;
        aimArrow.position.copy(actor.ring.position);
        aimArrow.position.y += 0.06;
        aimArrow.setDirection(aimDirection.multiplyScalar(1 / distance));
        const length = Math.min(distance, 3);
        aimArrow.setLength(length, Math.min(0.25, length * 0.3), 0.18);
      }
    }
  }

  // 3. Interpolate generic props (boomerangs, bombs, balls, flags...)
  const props1ById = new Map<string, any>();
  for (const p of f1.props || []) props1ById.set(p.id, p);
  const seenProps = new Set<string>();

  for (const p0 of f0.props || []) {
    seenProps.add(p0.id);
    let pe = propMap.get(p0.id);
    if (!pe) {
      const def = props.replay.prop_defs?.[p0.def];
      const group = buildPropMesh(def, p0.color || "#0F62FE");
      const trailGeom = new THREE.BufferGeometry();
      const trailMat = new THREE.LineBasicMaterial({ color: p0.color || "#0F62FE", transparent: true, opacity: 0.55 });
      const trail = new THREE.Line(trailGeom, trailMat);
      scene.add(group);
      scene.add(trail);
      pe = { group, trail, pts: [] };
      propMap.set(p0.id, pe);
    }

    const p1 = props1ById.get(p0.id) || p0;
    const px = p0.x + (p1.x - p0.x) * alpha;
    const py = p0.y + (p1.y - p0.y) * alpha;
    const pz = p0.z + (p1.z - p0.z) * alpha;

    pe.group.visible = true;
    pe.group.position.set(px, py, pz);
    const rx = lerpAngle(p0.rx || 0, p1.rx ?? p0.rx ?? 0, alpha);
    const ry = p0.spin
      ? elapsedSec * p0.spin
      : lerpAngle(p0.ry ?? p0.yaw ?? 0, p1.ry ?? p1.yaw ?? p0.ry ?? p0.yaw ?? 0, alpha);
    const rz = lerpAngle(p0.rz || 0, p1.rz ?? p0.rz ?? 0, alpha);
    pe.group.rotation.set(rx, ry, rz);

    const sx = (p0.sx ?? 1) + ((p1.sx ?? p0.sx ?? 1) - (p0.sx ?? 1)) * alpha;
    const sy = (p0.sy ?? 1) + ((p1.sy ?? p0.sy ?? 1) - (p0.sy ?? 1)) * alpha;
    const sz = (p0.sz ?? 1) + ((p1.sz ?? p0.sz ?? 1) - (p0.sz ?? 1)) * alpha;
    pe.group.scale.set(sx, sy, sz);

    if (p0.trail) {
      pe.pts.push(new THREE.Vector3(px, py, pz));
      if (pe.pts.length > 14) pe.pts.shift();
      pe.trail.geometry.setFromPoints(pe.pts);
      pe.trail.visible = true;
    } else {
      pe.pts = [];
      pe.trail.visible = false;
    }
  }
  for (const [id, pe] of propMap.entries()) {
    if (!seenProps.has(id)) {
      pe.group.visible = false;
      pe.trail.visible = false;
      pe.pts = [];
    }
  }

  // 3.5. Interpolate structural 3D beams (bridges, trusses, cables, lasers)
  const beams0 = f0.beams || [];
  const beams1 = f1.beams || [];
  const beams1ById = new Map<any, any>();
  for (const b of beams1) {
    if (b.id !== undefined) beams1ById.set(b.id, b);
  }
  let usedBeams = 0;
  const seenJoints = new Map<string, [number, number, number]>();
  for (let bi = 0; bi < beams0.length; bi++) {
    const b0 = beams0[bi];
    const b1 =
      (b0.id !== undefined ? beams1ById.get(b0.id) : null) ||
      (beams1.length === beams0.length ? beams1[bi] : null) ||
      b0;
    tmpV0.set(
      b0.p0[0] + (b1.p0[0] - b0.p0[0]) * alpha,
      b0.p0[1] + (b1.p0[1] - b0.p0[1]) * alpha,
      b0.p0[2] + (b1.p0[2] - b0.p0[2]) * alpha
    );
    tmpV1.set(
      b0.p1[0] + (b1.p1[0] - b0.p1[0]) * alpha,
      b0.p1[1] + (b1.p1[1] - b0.p1[1]) * alpha,
      b0.p1[2] + (b1.p1[2] - b0.p1[2]) * alpha
    );
    tmpDir.subVectors(tmpV1, tmpV0);
    const len = tmpDir.length();
    if (len < 1e-4) continue;

    let mesh = beamPool[usedBeams];
    if (!mesh) {
      mesh = new THREE.Mesh(
        unitBeamGeom,
        new THREE.MeshStandardMaterial({ color: "#4B5563", roughness: 0.42, metalness: 0.3 })
      );
      mesh.castShadow = true;
      mesh.receiveShadow = true;
      beamGroup.add(mesh);
      beamPool.push(mesh);
    }
    usedBeams++;

    tmpMid.addVectors(tmpV0, tmpV1).multiplyScalar(0.5);
    const radius = b0.radius ?? 0.07;
    mesh.visible = true;
    mesh.position.copy(tmpMid);
    mesh.quaternion.setFromUnitVectors(UP_Y, tmpDir.divideScalar(len));
    mesh.scale.set(radius, len, radius);

    const mat = mesh.material as THREE.MeshStandardMaterial;
    if (b0.color) {
      mat.color.set(b0.color);
    } else if (typeof b0.stress === "number") {
      const s0 = b0.stress;
      const s1 = typeof b1.stress === "number" ? b1.stress : s0;
      stressToColor(s0 + (s1 - s0) * alpha, mat.color);
    } else {
      mat.color.set("#4B5563");
    }

    const k0 = `${Math.round(tmpV0.x * 10)},${Math.round(tmpV0.y * 10)},${Math.round(tmpV0.z * 10)}`;
    const k1 = `${Math.round(tmpV1.x * 10)},${Math.round(tmpV1.y * 10)},${Math.round(tmpV1.z * 10)}`;
    if (!seenJoints.has(k0)) seenJoints.set(k0, [tmpV0.x, tmpV0.y, tmpV0.z]);
    if (!seenJoints.has(k1)) seenJoints.set(k1, [tmpV1.x, tmpV1.y, tmpV1.z]);
  }
  for (let i = usedBeams; i < beamPool.length; i++) {
    beamPool[i].visible = false;
  }
  let usedJoints = 0;
  for (const [jx, jy, jz] of seenJoints.values()) {
    let jm = jointPool[usedJoints];
    if (!jm) {
      jm = new THREE.Mesh(jointGeom, jointMat);
      jm.castShadow = true;
      jointGroup.add(jm);
      jointPool.push(jm);
    }
    usedJoints++;
    jm.visible = true;
    jm.position.set(jx, jy, jz);
  }
  for (let i = usedJoints; i < jointPool.length; i++) {
    jointPool[i].visible = false;
  }

  // 4. Render generic frame FX (rings, slash arcs, bursts)
  while (fxGroup.children.length > 0) {
    fxGroup.remove(fxGroup.children[0]);
  }
  // Show FX from current tick and previous 2 ticks with fading opacity
  for (let back = 0; back <= 2; back++) {
    const idx = i0 - back;
    if (idx < 0) continue;
    const fade = 1 - back * 0.32;
    for (const fx of frames[idx].fx || []) {
      if (fx.kind === "ring") {
        const rad = (fx.radius || 1.0) * (0.65 + back * 0.25);
        const mesh = new THREE.Mesh(
          new THREE.RingGeometry(rad * 0.82, rad, 24),
          new THREE.MeshBasicMaterial({ color: fx.color || "#38BDF8", side: THREE.DoubleSide, transparent: true, opacity: fade * 0.8 })
        );
        mesh.rotation.x = -Math.PI / 2;
        mesh.position.set(fx.x, fx.y || 0.3, fx.z);
        fxGroup.add(mesh);
      } else if (fx.kind === "slash_arc") {
        const mesh = new THREE.Mesh(
          new THREE.RingGeometry(0.4, fx.radius || 1.5, 16, 1, -Math.PI / 3, (2 * Math.PI) / 3),
          new THREE.MeshBasicMaterial({ color: fx.color || "#FFFFFF", side: THREE.DoubleSide, transparent: true, opacity: fade * 0.72 })
        );
        mesh.rotation.x = -Math.PI / 2;
        mesh.rotation.z = -(fx.yaw || 0) + Math.PI / 2;
        mesh.position.set(fx.x, fx.y || 0.5, fx.z);
        fxGroup.add(mesh);
      } else if (fx.kind === "burst") {
        const cnt = Math.min(14, fx.count || 10);
        const cubeGeom = new THREE.BoxGeometry(0.14, 0.14, 0.14);
        const cubeMat = new THREE.MeshBasicMaterial({ color: fx.color || "#EF4444", transparent: true, opacity: fade });
        for (let p = 0; p < cnt; p++) {
          const ang = (p / cnt) * Math.PI * 2 + back * 0.3;
          const dist = 0.25 + back * 0.35 + (p % 3) * 0.12;
          const c = new THREE.Mesh(cubeGeom, cubeMat);
          c.position.set(fx.x + Math.cos(ang) * dist, (fx.y || 0.5) + 0.2 * (p % 3), fx.z + Math.sin(ang) * dist);
          fxGroup.add(c);
        }
      }
    }
  }
}

function loop(now: number) {
  rafId = requestAnimationFrame(loop);
  const dt = lastTimestamp ? Math.min(0.1, (now - lastTimestamp) / 1000) : 0;
  lastTimestamp = now;

  const tickRate = props.replay?.tick_rate || 20;
  const maxIdx = Math.max(0, totalFrames.value - 1);
  if (props.live) {
    playhead = Math.min(maxIdx, Math.max(maxIdx - 1, playhead + dt * tickRate));
  } else if (playing.value && maxIdx > 0) {
    playhead += dt * tickRate * speed.value;
    if (playhead >= maxIdx) {
      playhead = maxIdx;
      playing.value = false;
    }
  }

  const tSec = now / 1000;
  // Subtle rippling animation on stylized water surface
  if (waterMesh && waterBaseZ) {
    const pos = waterMesh.geometry.attributes.position as THREE.BufferAttribute;
    for (let i = 0; i < pos.count; i++) {
      const px = pos.getX(i);
      const py = pos.getY(i);
      pos.setZ(i, waterBaseZ[i] + Math.sin(px * 0.42 + tSec * 1.8) * 0.07 + Math.cos(py * 0.36 + tSec * 1.4) * 0.06);
    }
    pos.needsUpdate = true;
  }

  renderFrameAt(playhead, tSec);
  if (controls) controls.update();
  if (renderer && scene && camera) {
    renderer.render(scene, camera);
  }
}

function togglePlay() {
  if (playhead >= totalFrames.value - 1) playhead = 0;
  playing.value = !playing.value;
}

function stepBy(delta: number) {
  playing.value = false;
  playhead = Math.max(0, Math.min(totalFrames.value - 1, Math.round(playhead) + delta));
}

function seekTo(tick: number) {
  playhead = Math.max(0, Math.min(totalFrames.value - 1, tick));
  currentTick.value = Math.round(playhead);
  for (const pe of propMap.values()) pe.pts = [];
}

function onScrub(e: Event) {
  playing.value = false;
  seekTo(Number((e.target as HTMLInputElement).value));
}

function groundPointAt(clientX: number, clientY: number) {
  return camera && renderer ? pointerOnGround(camera, renderer.domElement.getBoundingClientRect(), clientX, clientY) : null;
}

defineExpose({ seekTo, groundPointAt });

function initScene() {
  const el = canvasHost.value;
  if (!el) return;
  disposeRenderer();
  const w = el.clientWidth || 860;
  const h = el.clientHeight || 520;

  scene = new THREE.Scene();
  camera = new THREE.PerspectiveCamera(36, w / h, 0.2, 260);

  renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: "high-performance" });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
  renderer.setSize(w, h);
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.06;
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  el.innerHTML = "";
  el.appendChild(renderer.domElement);

  // Subtle PBR Environment IBL for ceramic/metal luster
  const pmrem = new THREE.PMREMGenerator(renderer);
  scene.environment = pmrem.fromScene(new RoomEnvironment(), 0.04).texture;
  scene.environmentIntensity = 0.42;
  pmrem.dispose();

  const hemi = new THREE.HemisphereLight(0xdceeff, 0x6f8262, 0.68);
  scene.add(hemi);
  const sun = new THREE.DirectionalLight(0xfff3de, 1.9);
  sun.castShadow = true;
  sun.shadow.mapSize.set(2048, 2048);
  sun.shadow.bias = -0.0004;
  sun.shadow.normalBias = 0.025;
  scene.add(sun);

  const rim = new THREE.DirectionalLight(0xb8d8ff, 0.45);
  scene.add(rim);

  controls = new OrbitControls(camera, renderer.domElement);
  controls.enabled = !props.live;
  controls.enableDamping = true;
  controls.dampingFactor = 0.08;
  controls.maxPolarAngle = Math.PI * 0.56;

  buildWorld();
  if (props.aimGuide !== undefined) {
    aimArrow = new THREE.ArrowHelper(new THREE.Vector3(1, 0, 0), new THREE.Vector3(), 3, 0xffffff);
    for (const material of [aimArrow.line.material, aimArrow.cone.material].flat()) {
      material.depthTest = false;
    }
    aimArrow.line.renderOrder = aimArrow.cone.renderOrder = 10;
    aimArrow.visible = false;
    scene.add(aimArrow);
  }
  const W = props.replay?.world?.width || 18;
  const D = props.replay?.world?.depth || 12;
  const scSpan = Math.max(W, D) * 0.85 + 6;
  sun.shadow.camera.left = -scSpan;
  sun.shadow.camera.right = scSpan;
  sun.shadow.camera.top = scSpan;
  sun.shadow.camera.bottom = -scSpan;
  sun.shadow.camera.near = 2;
  sun.shadow.camera.far = scSpan * 4 + 40;
  sun.shadow.camera.updateProjectionMatrix();
  sun.position.set(worldCenter.x - scSpan * 0.65, scSpan * 1.35, worldCenter.z + scSpan * 0.72);
  sun.target.position.copy(worldCenter);
  scene.add(sun.target);
  rim.position.set(worldCenter.x + scSpan * 0.8, scSpan * 0.7, worldCenter.z - scSpan * 0.8);
  playhead = 0;
  playing.value = true;
  lastTimestamp = 0;
  cancelAnimationFrame(rafId);
  rafId = requestAnimationFrame(loop);
}

function handleResize() {
  const el = canvasHost.value;
  if (!el || !renderer || !camera) return;
  const w = el.clientWidth;
  const h = el.clientHeight;
  if (w > 0 && h > 0) {
    camera.aspect = w / h;
    camera.updateProjectionMatrix();
    renderer.setSize(w, h);
  }
}

onMounted(() => {
  initScene();
  window.addEventListener("resize", handleResize);
});

watch(() => props.replay, initScene);

function disposeRenderer() {
  cancelAnimationFrame(rafId);
  controls?.dispose();
  aimArrow?.dispose();
  aimArrow = null;
  renderer?.dispose();
  renderer?.forceContextLoss();
}

onBeforeUnmount(() => {
  window.removeEventListener("resize", handleResize);
  disposeRenderer();
});
</script>

<style scoped>
.theater {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.theater-stage {
  position: relative;
  height: 540px;
}

.theater-canvas {
  width: 100%;
  height: 100%;
}

.theater-hud-top {
  position: absolute;
  top: 16px;
  left: 16px;
  display: flex;
  align-items: center;
  gap: 8px;
  pointer-events: none;
}

.theater-cam-btns {
  position: absolute;
  top: 16px;
  right: 16px;
  display: flex;
  gap: 8px;
}

.theater-controls {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.scrubber-wrap {
  position: relative;
  padding-top: 12px;
}

.event-markers {
  position: absolute;
  left: 6px;
  right: 6px;
  top: 0;
  height: 8px;
  pointer-events: none;
}

.marker {
  position: absolute;
  top: 0;
  width: 3px;
  height: 8px;
  border-radius: 2px;
  background: var(--text-muted);
}

.marker--death {
  background: var(--danger);
}

.marker--collapse {
  background: var(--warning);
}

.scrubber {
  width: 100%;
  accent-color: var(--accent);
  cursor: pointer;
}

.controls-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
}

.controls-group {
  display: flex;
  align-items: center;
  gap: 8px;
}

.tick-readout {
  font-size: 13px;
  color: var(--text-secondary);
}
</style>
