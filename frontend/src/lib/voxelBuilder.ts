/**
 * Pure Three.js articulated voxel avatar builder for voxkit-json-v1.
 * Directly renders ALL 13 MIT built-in meow-ai-arena characters AND any custom AI-uploaded voxel JSON.
 *
 * Coordinate conversion:
 *   voxkit: x right (char left), y back (facing -Y), z up, feet at z=0
 *   Three.js: X = x, Y = z (up), Z = -y (facing +Z!)
 */
import * as THREE from "three";

export interface VoxelPartData {
  pivot: [number, number, number];
  outline?: boolean;
  voxels?: [number, number, number, string][];
  paint?: [number, number, number, number, string][];
  slabs?: [number, number, number, number, number, number, string][];
}

export interface VoxelModelData {
  key?: string;
  unit?: number;
  hz?: number;
  scale?: number;
  palette?: Record<string, string>;
  parts: Record<string, VoxelPartData>;
}

export interface RiggedVoxelAvatar {
  root: THREE.Group;
  parts: Record<string, THREE.Group>;
  setFace: (face: "open" | "tight" | "happy") => void;
  setStealth: (stealth: boolean) => void;
  applyAnim: (anim: string, timeSec: number) => void;
}

// voxkit directions: 0:+X, 1:-X, 2:+Y(back), 3:-Y(front), 4:+Z(top), 5:-Z(bottom)
const DIRS: [number, number, number][] = [
  [1, 0, 0],
  [-1, 0, 0],
  [0, 1, 0],
  [0, -1, 0],
  [0, 0, 1],
  [0, 0, -1],
];

// Counter-clockwise quads in voxkit space, will be converted (x, y, z) -> (x, z, -y)
// Note: (x, y, z) -> (x, z, -y) has determinant +1 (proper rotation +90 deg around X!), so winding is preserved!
const QUADS: [number, number, number][][] = [
  [[1, 0, 0], [1, 1, 0], [1, 1, 1], [1, 0, 1]], // +X
  [[0, 0, 0], [0, 0, 1], [0, 1, 1], [0, 1, 0]], // -X
  [[0, 1, 0], [0, 1, 1], [1, 1, 1], [1, 1, 0]], // +Y (back -> -Z in Three)
  [[0, 0, 0], [1, 0, 0], [1, 0, 1], [0, 0, 1]], // -Y (front -> +Z in Three)
  [[0, 0, 1], [1, 0, 1], [1, 1, 1], [0, 1, 1]], // +Z (top -> +Y in Three)
  [[0, 0, 0], [0, 1, 0], [1, 1, 0], [1, 0, 0]], // -Z (bottom -> -Y in Three)
];

const NORMALS_THREE: [number, number, number][] = [
  [1, 0, 0],
  [-1, 0, 0],
  [0, 0, -1],
  [0, 0, 1],
  [0, 1, 0],
  [0, -1, 0],
];

function buildPartGeometry(part: VoxelPartData, unit: number): THREE.BufferGeometry | null {
  const voxels = part.voxels || [];
  const slabs = part.slabs || [];
  if (voxels.length === 0 && slabs.length === 0) return null;

  const [px, py, pz] = part.pivot || [0, 0, 0];
  const occupied = new Set<string>();
  for (const [x, y, z] of voxels) {
    occupied.add(`${x},${y},${z}`);
  }
  const paintMap = new Map<string, string>();
  for (const [x, y, z, d, col] of part.paint || []) {
    paintMap.set(`${x},${y},${z},${d}`, col);
  }

  const positions: number[] = [];
  const normals: number[] = [];
  const colors: number[] = [];
  const indices: number[] = [];
  const tmpColor = new THREE.Color();

  const pushQuad = (pts: [number, number, number][], n: [number, number, number], hex: string) => {
    tmpColor.set(hex);
    const base = positions.length / 3;
    for (const [vx, vy, vz] of pts) {
      // Subtract pivot and map (x, y, z) -> (x, z, -y)
      positions.push((vx - px) * unit, (vz - pz) * unit, -(vy - py) * unit);
      normals.push(n[0], n[1], n[2]);
      colors.push(tmpColor.r, tmpColor.g, tmpColor.b);
    }
    indices.push(base, base + 1, base + 2, base, base + 2, base + 3);
  };

  for (const [x, y, z, col] of voxels) {
    for (let d = 0; d < 6; d++) {
      const [dx, dy, dz] = DIRS[d];
      if (occupied.has(`${x + dx},${y + dy},${z + dz}`)) continue;
      const faceCol = paintMap.get(`${x},${y},${z},${d}`) || col;
      const q = QUADS[d].map(([a, b, e]) => [x + a, y + b, z + e] as [number, number, number]);
      pushQuad(q, NORMALS_THREE[d], faceCol);
    }
  }

  for (const [x0, x1, y0, y1, z0, z1, col] of slabs) {
    for (let d = 0; d < 6; d++) {
      const q = QUADS[d].map(
        ([a, b, e]) => [a ? x1 : x0, b ? y1 : y0, e ? z1 : z0] as [number, number, number]
      );
      pushQuad(q, NORMALS_THREE[d], col);
    }
  }

  if (positions.length === 0) return null;
  const geom = new THREE.BufferGeometry();
  geom.setAttribute("position", new THREE.Float32BufferAttribute(positions, 3));
  geom.setAttribute("normal", new THREE.Float32BufferAttribute(normals, 3));
  geom.setAttribute("color", new THREE.Float32BufferAttribute(colors, 3));
  geom.setIndex(indices);
  return geom;
}

export function buildVoxelAvatar(data: VoxelModelData, worldScale = 1.0): RiggedVoxelAvatar {
  const unit = (data.unit || 0.07) * (data.scale || 1.0) * worldScale;
  const root = new THREE.Group();
  const parts: Record<string, THREE.Group> = {};
  const materials: THREE.MeshStandardMaterial[] = [];

  const bodyAnchor = new THREE.Group();
  root.add(bodyAnchor);

  const headAttachments = new Set(["hairback", "tailL", "tailR", "face_open", "face_tight", "face_happy", "accessory"]);
  const partEntries = Object.entries(data.parts || {});

  // First build groups & meshes
  for (const [name, pdata] of partEntries) {
    const grp = new THREE.Group();
    grp.name = name;
    const [px, py, pz] = pdata.pivot || [0, 0, 0];
    grp.position.set(px * unit, pz * unit, -py * unit);
    grp.userData.basePos = grp.position.clone();

    const geom = buildPartGeometry(pdata, unit);
    if (geom) {
      const mat = new THREE.MeshStandardMaterial({
        vertexColors: true,
        roughness: 0.62,
        metalness: 0.05,
        transparent: false,
        opacity: 1.0,
      });
      materials.push(mat);
      const mesh = new THREE.Mesh(geom, mat);
      mesh.castShadow = pdata.outline !== false;
      mesh.receiveShadow = true;
      grp.add(mesh);
    }
    parts[name] = grp;
  }

  // Assemble hierarchy: head children attach to head; everything else attaches to bodyAnchor
  const headGrp = parts["head"];
  for (const [name, grp] of Object.entries(parts)) {
    if (headGrp && headAttachments.has(name)) {
      const hp = headGrp.userData.basePos as THREE.Vector3;
      const gp = grp.userData.basePos as THREE.Vector3;
      grp.position.copy(gp).sub(hp);
      grp.userData.basePos = grp.position.clone();
      headGrp.add(grp);
    } else {
      bodyAnchor.add(grp);
    }
  }

  const setFace = (face: "open" | "tight" | "happy") => {
    for (const f of ["open", "tight", "happy"] as const) {
      const fg = parts[`face_${f}`];
      if (fg) fg.visible = f === face;
    }
  };
  setFace("open");

  const setStealth = (stealth: boolean) => {
    for (const m of materials) {
      m.transparent = stealth;
      m.opacity = stealth ? 0.36 : 1.0;
    }
  };

  const applyAnim = (anim: string, t: number) => {
    // Reset local rotations cleanly
    bodyAnchor.position.set(0, 0, 0);
    bodyAnchor.rotation.set(0, 0, 0);
    for (const [name, grp] of Object.entries(parts)) {
      grp.rotation.set(0, 0, 0);
      if (grp.userData.basePos) grp.position.copy(grp.userData.basePos);
    }

    const armA = parts["armA"];
    const armB = parts["armB"];
    const footA = parts["footA"];
    const footB = parts["footB"];
    const head = parts["head"];
    const hair = parts["hairback"];
    const tail = parts["tail"];

    if (anim === "run" || anim === "walk") {
      const freq = anim === "run" ? 16 : 10;
      const s = Math.sin(t * freq);
      bodyAnchor.position.y = Math.abs(s) * 0.055;
      bodyAnchor.rotation.x = 0.12;
      if (footA) footA.rotation.x = s * 0.7;
      if (footB) footB.rotation.x = -s * 0.7;
      if (armA) armA.rotation.x = -s * 0.55;
      if (armB) armB.rotation.x = s * 0.55;
      if (hair) hair.rotation.x = 0.25 + Math.abs(s) * 0.18;
      if (tail) tail.rotation.y = s * 0.25;
    } else if (anim === "throw") {
      bodyAnchor.rotation.y = -0.35;
      if (armA) {
        armA.rotation.x = -1.6;
        armA.rotation.z = -0.3;
      }
      if (armB) armB.rotation.x = 0.4;
    } else if (anim === "slash" || anim === "attack") {
      bodyAnchor.rotation.y = Math.sin(t * 28) * 0.7;
      bodyAnchor.rotation.x = 0.18;
      if (armA) {
        armA.rotation.x = -1.3;
        armA.rotation.z = -0.8;
      }
    } else if (anim === "kick") {
      bodyAnchor.rotation.x = -0.22;
      if (footA) footA.rotation.x = -1.1;
      if (armA) armA.rotation.z = -0.5;
      if (armB) armB.rotation.z = 0.5;
    } else if (anim === "dash") {
      bodyAnchor.rotation.x = 0.42;
      bodyAnchor.position.y = 0.08;
      if (armA) armA.rotation.x = 0.9;
      if (armB) armB.rotation.x = 0.9;
      if (hair) hair.rotation.x = 0.65;
    } else if (anim === "stun" || anim === "hit") {
      bodyAnchor.rotation.z = Math.sin(t * 24) * 0.28;
      bodyAnchor.rotation.x = -0.25;
      if (armA) armA.rotation.z = -1.1;
      if (armB) armB.rotation.z = 1.1;
    } else if (anim === "recall") {
      bodyAnchor.position.y = Math.sin(t * 10) * 0.03;
      if (armA) armA.rotation.x = -2.2;
      if (armB) armB.rotation.x = -2.2;
    } else if (anim === "ko") {
      bodyAnchor.rotation.x = -Math.PI / 2;
      bodyAnchor.position.y = 0.14;
    } else if (anim === "victory" || anim === "jump") {
      const hop = Math.abs(Math.sin(t * 8));
      bodyAnchor.position.y = hop * 0.24;
      if (armA) armA.rotation.x = -2.4;
      if (armB) armB.rotation.x = -2.4;
      if (head) head.rotation.z = Math.sin(t * 8) * 0.12;
    } else {
      // Gentle idle breathing
      const b = Math.sin(t * 3.2);
      bodyAnchor.position.y = b * 0.015;
      if (hair) hair.rotation.x = 0.05 + b * 0.04;
      if (tail) tail.rotation.y = b * 0.12;
    }
  };

  return { root, parts, setFace, setStealth, applyAnim };
}

function makePropPbrMaterial(color: string, propDef?: any): THREE.MeshStandardMaterial {
  const matKind = propDef?.material || "";
  let roughness = propDef?.roughness ?? 0.52;
  let metalness = propDef?.metalness ?? 0.08;
  if (matKind === "steel" || matKind === "metal") {
    roughness = 0.32;
    metalness = 0.55;
  } else if (matKind === "wood") {
    roughness = 0.78;
    metalness = 0.02;
  } else if (matKind === "rubber") {
    roughness = 0.88;
    metalness = 0.0;
  } else if (matKind === "glass") {
    roughness = 0.14;
    metalness = 0.12;
  }
  return new THREE.MeshStandardMaterial({ color, roughness, metalness });
}

/** Build a generic 3D prop mesh from replay.prop_defs[key].
 * Supports: 'voxel_mesh' | 'box' | 'cylinder' | 'sphere' | 'composite'
 */
export function buildPropMesh(propDef: any, fallbackColor = "#0F62FE"): THREE.Group {
  const grp = new THREE.Group();
  if (!propDef || typeof propDef !== "object") {
    const geom = new THREE.OctahedronGeometry(0.22);
    grp.add(new THREE.Mesh(geom, makePropPbrMaterial(fallbackColor)));
    return grp;
  }

  const col = propDef.color || fallbackColor;

  if (propDef.kind === "voxel_mesh" && Array.isArray(propDef.voxels)) {
    const sc = propDef.scale || 0.08;
    const geom = new THREE.BoxGeometry(sc, sc * 0.65, sc);
    let cx = 0, cy = 0, cz = 0;
    for (const [vx, vy, vz] of propDef.voxels) {
      cx += vx; cy += vy; cz += vz;
    }
    const n = Math.max(1, propDef.voxels.length);
    cx /= n; cy /= n; cz /= n;

    for (const [vx, vy, vz, vcol] of propDef.voxels) {
      const c = vcol === "#FFFFFF" ? fallbackColor : vcol;
      const m = new THREE.Mesh(geom, makePropPbrMaterial(c, propDef));
      m.position.set((vx - cx) * sc, (vy - cy) * sc, (vz - cz) * sc);
      m.castShadow = true;
      grp.add(m);
    }
  } else if (propDef.kind === "box") {
    const [w, h, d] = Array.isArray(propDef.size)
      ? propDef.size
      : [propDef.w || 0.5, propDef.h || 0.5, propDef.d || 0.5];
    const m = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), makePropPbrMaterial(col, propDef));
    m.castShadow = true;
    m.receiveShadow = true;
    grp.add(m);
  } else if (propDef.kind === "cylinder") {
    const rTop = propDef.radius_top ?? propDef.radius ?? 0.25;
    const rBot = propDef.radius_bottom ?? propDef.radius ?? 0.25;
    const h = propDef.height ?? 0.4;
    const segs = propDef.segments ?? 18;
    const m = new THREE.Mesh(new THREE.CylinderGeometry(rTop, rBot, h, segs), makePropPbrMaterial(col, propDef));
    if (propDef.axis === "z") m.rotation.x = Math.PI / 2;
    else if (propDef.axis === "x") m.rotation.z = Math.PI / 2;
    m.castShadow = true;
    m.receiveShadow = true;
    grp.add(m);
  } else if (propDef.kind === "sphere") {
    const m = new THREE.Mesh(new THREE.SphereGeometry(propDef.radius ?? 0.25, 18, 14), makePropPbrMaterial(col, propDef));
    m.castShadow = true;
    m.receiveShadow = true;
    grp.add(m);
  } else if (propDef.kind === "composite" && Array.isArray(propDef.shapes)) {
    for (const sh of propDef.shapes) {
      const child = buildPropMesh(sh, col);
      if (Array.isArray(sh.offset) && sh.offset.length === 3) {
        child.position.set(sh.offset[0], sh.offset[1], sh.offset[2]);
      }
      grp.add(child);
    }
  } else {
    const geom = new THREE.OctahedronGeometry(0.22);
    grp.add(new THREE.Mesh(geom, makePropPbrMaterial(col, propDef)));
  }
  return grp;
}
