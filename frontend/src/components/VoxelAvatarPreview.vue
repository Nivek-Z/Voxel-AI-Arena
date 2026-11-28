<template>
  <div ref="container" class="voxel-preview" :style="{ height: height + 'px' }"></div>
</template>

<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from "vue";
import * as THREE from "three";
import { buildVoxelAvatar, type RiggedVoxelAvatar, type VoxelModelData } from "../lib/voxelBuilder";

const props = withDefaults(
  defineProps<{
    voxelData: VoxelModelData | null;
    height?: number;
    anim?: string;
    interactive?: boolean;
  }>(),
  {
    height: 220,
    anim: "idle",
    interactive: true,
  }
);

const container = ref<HTMLDivElement | null>(null);
let renderer: THREE.WebGLRenderer | null = null;
let scene: THREE.Scene | null = null;
let camera: THREE.PerspectiveCamera | null = null;
let avatar: RiggedVoxelAvatar | null = null;
let rafId = 0;
let drag = false;
let lastX = 0;
let rotY = 0.45;
let startTime = performance.now();

function rebuildAvatar() {
  if (!scene) return;
  if (avatar) {
    scene.remove(avatar.root);
    avatar = null;
  }
  if (!props.voxelData) return;
  avatar = buildVoxelAvatar(props.voxelData, 1.35);
  avatar.root.rotation.y = rotY;
  scene.add(avatar.root);
}

function animate() {
  rafId = requestAnimationFrame(animate);
  if (!renderer || !scene || !camera) return;
  const elapsed = (performance.now() - startTime) / 1000;
  if (avatar) {
    if (!drag) rotY += 0.008;
    avatar.root.rotation.y = rotY;
    avatar.applyAnim(props.anim, elapsed);
  }
  renderer.render(scene, camera);
}

function onDown(e: PointerEvent) {
  if (!props.interactive) return;
  drag = true;
  lastX = e.clientX;
}

function onMove(e: PointerEvent) {
  if (!drag) return;
  rotY += (e.clientX - lastX) * 0.012;
  lastX = e.clientX;
}

function onUp() {
  drag = false;
}

onMounted(() => {
  const el = container.value;
  if (!el) return;
  const w = el.clientWidth || 240;
  const h = props.height;

  scene = new THREE.Scene();
  scene.background = new THREE.Color("#F8F9FC");

  camera = new THREE.PerspectiveCamera(34, w / h, 0.1, 40);
  camera.position.set(0, 1.35, 3.3);
  camera.lookAt(0, 0.65, 0);

  const hemi = new THREE.HemisphereLight(0xffffff, 0xd8dce4, 1.05);
  scene.add(hemi);
  const sun = new THREE.DirectionalLight(0xfffaf0, 1.1);
  sun.position.set(3, 6, 4);
  scene.add(sun);

  const disc = new THREE.Mesh(
    new THREE.CylinderGeometry(0.68, 0.72, 0.04, 24),
    new THREE.MeshLambertMaterial({ color: "#E6EAF0" })
  );
  disc.position.y = -0.02;
  scene.add(disc);

  renderer = new THREE.WebGLRenderer({ antialias: true });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
  renderer.setSize(w, h);
  el.appendChild(renderer.domElement);

  el.addEventListener("pointerdown", onDown);
  window.addEventListener("pointermove", onMove);
  window.addEventListener("pointerup", onUp);

  rebuildAvatar();
  animate();
});

watch(() => props.voxelData, rebuildAvatar, { deep: true });

onBeforeUnmount(() => {
  cancelAnimationFrame(rafId);
  window.removeEventListener("pointermove", onMove);
  window.removeEventListener("pointerup", onUp);
  if (renderer) {
    renderer.dispose();
    renderer.domElement.remove();
  }
});
</script>

<style scoped>
.voxel-preview {
  width: 100%;
  border-radius: var(--radius-md);
  overflow: hidden;
  cursor: grab;
  user-select: none;
  background: var(--surface);
}
.voxel-preview:active {
  cursor: grabbing;
}
</style>
