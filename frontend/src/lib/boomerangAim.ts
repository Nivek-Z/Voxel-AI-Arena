import { Plane, Raycaster, Vector2, Vector3, type Camera } from "three";

export type GroundPoint = { x: number; z: number };

const raycaster = new Raycaster();
const ground = new Plane(new Vector3(0, 1, 0), 0);
const pointer = new Vector2();
const hit = new Vector3();

export function pointerOnGround(
  camera: Camera,
  viewport: Pick<DOMRectReadOnly, "left" | "top" | "width" | "height">,
  clientX: number,
  clientY: number,
): GroundPoint | null {
  if (viewport.width <= 0 || viewport.height <= 0) return null;
  const u = (clientX - viewport.left) / viewport.width;
  const v = (clientY - viewport.top) / viewport.height;
  if (u < 0 || u > 1 || v < 0 || v > 1) return null;
  pointer.set(u * 2 - 1, 1 - v * 2);
  camera.updateMatrixWorld();
  raycaster.setFromCamera(pointer, camera);
  return raycaster.ray.intersectPlane(ground, hit) ? { x: hit.x, z: hit.z } : null;
}

export function throwAim(from: GroundPoint, target: GroundPoint) {
  const x = target.x - from.x;
  const z = target.z - from.z;
  const distance = Math.hypot(x, z);
  if (!Number.isFinite(distance) || distance < 0.001) return null;
  return { aim_x: Math.round(1000 * x / distance) || 0, aim_y: Math.round(1000 * z / distance) || 0 };
}
