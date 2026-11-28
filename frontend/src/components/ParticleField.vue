<template>
  <canvas ref="canvasRef" class="particle-canvas" aria-hidden="true"></canvas>
</template>

<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from "vue";

const props = withDefaults(
  defineProps<{
    variant?: "hero" | "dark";
    count?: number;
  }>(),
  {
    variant: "hero",
    count: 260,
  }
);

interface Particle {
  // Normalized polar/grid seed
  angle: number;
  ringNorm: number;
  speed: number;
  phase: number;
  baseLen: number;
  radius: number;
  isDot: boolean;
  driftX: number;
  driftY: number;
}

const canvasRef = ref<HTMLCanvasElement | null>(null);
let ctx: CanvasRenderingContext2D | null = null;
let rafId = 0;
let width = 0;
let height = 0;
let dpr = 1;
let particles: Particle[] = [];

// Smooth cursor tracking (normalized 0..1 relative to canvas)
let targetPointerX = 0.5;
let targetPointerY = 0.48;
let pointerX = 0.5;
let pointerY = 0.48;
let pointerActive = false;

// Spectral palette inspired by antigravity.google: cobalt blue -> periwinkle -> coral rose -> warm amber
function spectralColor(angleRad: number, alpha: number): string {
  const norm = ((angleRad % (Math.PI * 2)) + Math.PI * 2) % (Math.PI * 2) / (Math.PI * 2);
  const stops: [number, [number, number, number]][] = [
    [0.0, [50, 121, 249]],   // Cobalt Blue (#3279F9)
    [0.28, [122, 108, 246]], // Periwinkle Violet
    [0.52, [234, 84, 112]],  // Coral Rose
    [0.74, [242, 178, 65]],  // Warm Amber
    [1.0, [50, 121, 249]],   // Wrap to Cobalt
  ];
  let i = 0;
  while (i < stops.length - 2 && norm > stops[i + 1][0]) i++;
  const [t0, c0] = stops[i];
  const [t1, c1] = stops[i + 1];
  const f = (norm - t0) / Math.max(0.0001, t1 - t0);
  const r = Math.round(c0[0] + (c1[0] - c0[0]) * f);
  const g = Math.round(c0[1] + (c1[1] - c0[1]) * f);
  const b = Math.round(c0[2] + (c1[2] - c0[2]) * f);
  return `rgba(${r}, ${g}, ${b}, ${alpha.toFixed(3)})`;
}

function seedParticles() {
  particles = [];
  // Deterministic PRNG so first paint looks composed and balanced
  let s = props.variant === "dark" ? 4219 : 1337;
  const rand = () => {
    s = (s * 1664525 + 1013904223) >>> 0;
    return s / 4294967296;
  };
  const total = props.count;
  for (let i = 0; i < total; i++) {
    const angle = (i / total) * Math.PI * 2 + (rand() - 0.5) * 0.25;
    // Concentric airy distribution leaving the inner headline zone open and crisp
    const ringNorm = props.variant === "dark"
      ? 0.18 + Math.pow(rand(), 0.72) * 0.92
      : 0.28 + Math.pow(rand(), 0.78) * 0.76;
    particles.push({
      angle,
      ringNorm,
      speed: (rand() * 0.45 + 0.15) * (rand() > 0.5 ? 1 : -1),
      phase: rand() * Math.PI * 2,
      baseLen: 2.2 + rand() * 4.4,
      radius: 1.05 + rand() * 1.15,
      isDot: rand() < 0.34,
      driftX: (rand() - 0.5) * 0.18,
      driftY: (rand() - 0.5) * 0.18,
    });
  }
}

function resize() {
  const canvas = canvasRef.value;
  if (!canvas) return;
  const rect = canvas.getBoundingClientRect();
  width = Math.max(1, rect.width);
  height = Math.max(1, rect.height);
  dpr = Math.min(window.devicePixelRatio || 1, 2);
  canvas.width = Math.floor(width * dpr);
  canvas.height = Math.floor(height * dpr);
  ctx = canvas.getContext("2d");
  if (ctx) {
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }
}

function onPointerMove(e: PointerEvent) {
  const canvas = canvasRef.value;
  if (!canvas) return;
  const rect = canvas.getBoundingClientRect();
  if (e.clientY < rect.top - 120 || e.clientY > rect.bottom + 120) {
    pointerActive = false;
    return;
  }
  pointerActive = true;
  targetPointerX = Math.max(0.08, Math.min(0.92, (e.clientX - rect.left) / Math.max(1, rect.width)));
  targetPointerY = Math.max(0.08, Math.min(0.92, (e.clientY - rect.top) / Math.max(1, rect.height)));
}

function onPointerLeave() {
  pointerActive = false;
}

function draw(now: number) {
  rafId = requestAnimationFrame(draw);
  if (!ctx || width <= 1 || height <= 1) return;

  const t = now * 0.00045;
  // Gentle eased follow toward cursor or idle breathing center
  const idleX = 0.5 + Math.cos(t * 0.65) * 0.03;
  const idleY = 0.48 + Math.sin(t * 0.52) * 0.025;
  const gx = pointerActive ? targetPointerX : idleX;
  const gy = pointerActive ? targetPointerY : idleY;
  pointerX += (gx - pointerX) * 0.045;
  pointerY += (gy - pointerY) * 0.045;

  ctx.clearRect(0, 0, width, height);

  const cx = width * pointerX;
  const cy = height * pointerY;
  const rxBase = Math.max(width * 0.48, 380);
  const ryBase = Math.max(height * 0.54, 300);

  // Subtle pull shift of field center so vortex glides organically without jarring jumps
  const fieldCx = width * 0.5 + (cx - width * 0.5) * 0.32;
  const fieldCy = height * 0.48 + (cy - height * 0.48) * 0.32;

  for (let i = 0; i < particles.length; i++) {
    const p = particles[i];
    const wave = Math.sin(t * 1.4 + p.phase) * 0.045;
    const ang = p.angle + t * 0.08 * p.speed;
    const r = p.ringNorm + wave;

    let x = fieldCx + Math.cos(ang) * rxBase * r + Math.sin(t + p.phase) * 14 * p.driftX;
    let y = fieldCy + Math.sin(ang) * ryBase * r + Math.cos(t * 0.9 + p.phase) * 14 * p.driftY;

    // Gentle cursor field interaction
    const dx = x - cx;
    const dy = y - cy;
    const dist = Math.hypot(dx, dy) || 1;
    const influence = Math.exp(-Math.pow((dist - 190) / 210, 2));

    // Radial orientation pointing outward from focus (signature Antigravity vortex feel)
    const dirAngle = Math.atan2(dy, dx);
    const stretch = 1 + influence * 1.15;

    // Compute clean center fade-out so hero typography sits on pure breathable white
    const centerDx = (x - width * 0.5) / Math.max(width * 0.34, 240);
    const centerDy = (y - height * 0.48) / Math.max(height * 0.28, 150);
    const centerDist = Math.hypot(centerDx, centerDy);

    let alpha: number;
    if (props.variant === "dark") {
      // Soft luminous cobalt particles on dark CTA card (fade slightly behind left text block)
      const leftFade = x < width * 0.46 ? 0.35 + (x / (width * 0.46)) * 0.5 : 0.9;
      alpha = (0.28 + influence * 0.55) * leftFade;
      ctx.strokeStyle = `rgba(74, 142, 255, ${Math.min(0.88, alpha).toFixed(3)})`;
      ctx.fillStyle = `rgba(116, 174, 255, ${Math.min(0.82, alpha).toFixed(3)})`;
    } else {
      const innerClear = Math.max(0, Math.min(1, (centerDist - 0.58) / 0.55));
      const outerSoft = Math.max(0.15, Math.min(1, 1.38 - centerDist * 0.36));
      alpha = innerClear * outerSoft * (0.34 + influence * 0.52);
      if (alpha < 0.03) continue;
      // Color angle rotated smoothly from blue top-left -> violet -> rose -> amber bottom-right
      const colorAngle = Math.atan2(y - height * 0.45, x - width * 0.5) + Math.PI * 0.85;
      const col = spectralColor(colorAngle, alpha);
      ctx.strokeStyle = col;
      ctx.fillStyle = col;
    }

    if (p.isDot && influence < 0.45) {
      ctx.beginPath();
      ctx.arc(x, y, p.radius, 0, Math.PI * 2);
      ctx.fill();
    } else {
      const len = p.baseLen * stretch;
      const halfX = Math.cos(dirAngle) * len * 0.5;
      const halfY = Math.sin(dirAngle) * len * 0.5;
      ctx.lineWidth = p.radius * 1.15;
      ctx.lineCap = "round";
      ctx.beginPath();
      ctx.moveTo(x - halfX, y - halfY);
      ctx.lineTo(x + halfX, y + halfY);
      ctx.stroke();
    }
  }
}

onMounted(() => {
  seedParticles();
  resize();
  window.addEventListener("resize", resize);
  window.addEventListener("pointermove", onPointerMove, { passive: true });
  document.addEventListener("mouseleave", onPointerLeave);
  rafId = requestAnimationFrame(draw);
});

onBeforeUnmount(() => {
  cancelAnimationFrame(rafId);
  window.removeEventListener("resize", resize);
  window.removeEventListener("pointermove", onPointerMove);
  document.removeEventListener("mouseleave", onPointerLeave);
});
</script>

<style scoped>
.particle-canvas {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  pointer-events: none;
  display: block;
}
</style>
