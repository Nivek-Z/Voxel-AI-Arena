<template>
  <canvas ref="canvasRef" class="particle-canvas" aria-hidden="true"></canvas>
</template>

<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from "vue";

const props = withDefaults(
  defineProps<{
    variant?: "hero" | "dark";
  }>(),
  {
    variant: "hero",
  }
);

interface GridDot {
  hx: number; // home x
  hy: number; // home y
  phase: number;
  sizeVar: number;
  lenVar: number;
}

const canvasRef = ref<HTMLCanvasElement | null>(null);
let ctx: CanvasRenderingContext2D | null = null;
let rafId = 0;
let width = 0;
let height = 0;
let dpr = 1;
let dots: GridDot[] = [];

// Smoothly damped ring center (tracks cursor softly like antigravity.google)
let targetX = 0;
let targetY = 0;
let ringX = 0;
let ringY = 0;
let hasPointer = false;

// Smooth Google-inspired spectral gradient along the ring:
// predominantly luminous cobalt blue sweeping softly through violet, rose, and warm gold
const SPECTRUM: [number, [number, number, number]][] = [
  [0.0, [43, 108, 246]],   // Cobalt Blue (#2B6CF6)
  [0.36, [54, 114, 248]],  // Bright Blue
  [0.54, [126, 94, 232]],  // Soft Violet
  [0.70, [226, 78, 110]],  // Coral Rose
  [0.84, [242, 178, 58]],  // Warm Amber
  [1.0, [43, 108, 246]],   // Back to Cobalt
];

function sampleRingColor(tNorm: number): [number, number, number] {
  const n = ((tNorm % 1) + 1) % 1;
  let i = 0;
  while (i < SPECTRUM.length - 2 && n > SPECTRUM[i + 1][0]) i++;
  const [t0, c0] = SPECTRUM[i];
  const [t1, c1] = SPECTRUM[i + 1];
  const f = (n - t0) / Math.max(0.0001, t1 - t0);
  return [
    Math.round(c0[0] + (c1[0] - c0[0]) * f),
    Math.round(c0[1] + (c1[1] - c0[1]) * f),
    Math.round(c0[2] + (c1[2] - c0[2]) * f),
  ];
}

function buildGrid() {
  dots = [];
  if (width <= 1 || height <= 1) return;

  // Evenly-spaced jittered Poisson-like grid across the viewport (stationary home positions)
  const spacing = props.variant === "dark" ? 36 : 34;
  const cols = Math.ceil(width / spacing) + 2;
  const rows = Math.ceil(height / spacing) + 2;

  let seed = props.variant === "dark" ? 7331 : 4099;
  const rand = () => {
    seed = (seed * 1664525 + 1013904223) >>> 0;
    return seed / 4294967296;
  };

  const offsetX = (width - (cols - 1) * spacing) * 0.5;
  const offsetY = (height - (rows - 1) * spacing) * 0.5;

  for (let r = 0; r < rows; r++) {
    for (let c = 0; c < cols; c++) {
      // Hexagonal stagger + controlled organic jitter so spacing feels natural without clumping
      const hexShift = (r % 2) * (spacing * 0.5);
      const jx = (rand() - 0.5) * spacing * 0.68;
      const jy = (rand() - 0.5) * spacing * 0.68;
      const hx = offsetX + c * spacing + hexShift + jx;
      const hy = offsetY + r * spacing + jy;
      dots.push({
        hx,
        hy,
        phase: rand() * Math.PI * 2,
        sizeVar: 0.82 + rand() * 0.38,
        lenVar: 0.78 + rand() * 0.44,
      });
    }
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
  if (!hasPointer) {
    ringX = props.variant === "dark" ? width * 0.68 : width * 0.5;
    ringY = height * 0.48;
    targetX = ringX;
    targetY = ringY;
  }
  buildGrid();
}

function onPointerMove(e: PointerEvent) {
  const canvas = canvasRef.value;
  if (!canvas) return;
  const rect = canvas.getBoundingClientRect();
  if (e.clientY < rect.top - 80 || e.clientY > rect.bottom + 80) {
    hasPointer = false;
    return;
  }
  hasPointer = true;
  targetX = e.clientX - rect.left;
  targetY = e.clientY - rect.top;
}

function onPointerLeave() {
  hasPointer = false;
}

function draw(now: number) {
  rafId = requestAnimationFrame(draw);
  if (!ctx || width <= 1 || height <= 1) return;

  const t = now * 0.001;

  // Idle resting center gently breathes; active pointer glides smoothly
  const idleX = (props.variant === "dark" ? width * 0.68 : width * 0.5) + Math.cos(t * 0.35) * 26;
  const idleY = height * 0.48 + Math.sin(t * 0.28) * 18;
  const gx = hasPointer ? targetX : idleX;
  const gy = hasPointer ? targetY : idleY;

  // Smooth exponential ease (weightless antigravity follow)
  ringX += (gx - ringX) * 0.055;
  ringY += (gy - ringY) * 0.055;

  ctx.clearRect(0, 0, width, height);

  // Compact ring radius matching antigravity.google proportions (tight, never sprawled to screen corners)
  const baseR = props.variant === "dark"
    ? Math.min(width * 0.28, height * 0.62, 260)
    : Math.min(width * 0.26, height * 0.40, 310);
  const bandWidth = props.variant === "dark" ? 115 : 108;

  for (let i = 0; i < dots.length; i++) {
    const d = dots[i];

    // Very subtle stationary micro-bob (1–2px) so the grid stays calm & tactile
    const bx = d.hx + Math.sin(t * 0.7 + d.phase) * 1.8;
    const by = d.hy + Math.cos(t * 0.6 + d.phase * 1.3) * 1.8;

    const dx = bx - ringX;
    const dy = by - ringY;
    const dist = Math.hypot(dx, dy) || 1;
    const angle = Math.atan2(dy, dx);

    // Subtle organic wave along the ring contour (breathing soap-bubble feel, not a rigid compass circle)
    const organicR =
      baseR +
      Math.sin(angle * 2 + t * 0.65) * 24 +
      Math.cos(angle * 3 - t * 0.48) * 14 +
      Math.sin(t * 0.9) * 10;

    // Gaussian ring-band activation (0 far inside/outside, 1 right on the ring crest)
    const deltaR = dist - organicR;
    const band = Math.exp(-(deltaR * deltaR) / (2 * bandWidth * bandWidth));

    // Gentle outward radial displacement right on the ring crest (only a few pixels)
    const push = band * 8.5;
    const x = bx + (dx / dist) * push;
    const y = by + (dy / dist) * push;

    if (props.variant === "dark") {
      // Dark CTA card: faint tiny dots everywhere, blooming into crisp compact cobalt capsules on the ring
      if (band < 0.07) {
        ctx.fillStyle = "rgba(120, 155, 220, 0.14)";
        ctx.beginPath();
        ctx.arc(x, y, 0.85, 0, Math.PI * 2);
        ctx.fill();
      } else {
        const len = (1.4 + band * 4.4) * d.lenVar;
        const lw = (1.1 + band * 1.1) * d.sizeVar;
        const alpha = 0.18 + band * 0.74;
        const hx = Math.cos(angle) * len * 0.5;
        const hy = Math.sin(angle) * len * 0.5;

        ctx.strokeStyle = `rgba(68, 134, 255, ${alpha.toFixed(3)})`;
        ctx.lineWidth = lw;
        ctx.lineCap = "round";
        ctx.beginPath();
        ctx.moveTo(x - hx, y - hy);
        ctx.lineTo(x + hx, y + hy);
        ctx.stroke();
      }
      continue;
    }

    // Light Hero: keep quiet whisper-faint ambient dots outside/inside, crisp compact colored rice-grains on the ring
    if (band < 0.06) {
      // Whisper-faint ambient dust dot (barely there, preserves pure white whitespace)
      ctx.fillStyle = "rgba(155, 165, 185, 0.18)";
      ctx.beginPath();
      ctx.arc(x, y, 0.8, 0, Math.PI * 2);
      ctx.fill();
      continue;
    }

    // Color smoothly flows around the ring perimeter (mostly cobalt blue with soft violet/rose/gold arc)
    const hueNorm = (angle + Math.PI * 0.92) / (Math.PI * 2) + t * 0.015;
    const [rCol, gCol, bCol] = sampleRingColor(hueNorm);

    // Compact crisp capsule: max ~5.2px long × ~2.1px thick (NEVER giant long streaks!)
    const len = (1.2 + band * 4.1) * d.lenVar;
    const lw = (1.1 + band * 1.05) * d.sizeVar;
    const alpha = Math.min(0.92, 0.14 + band * 0.78);

    const hx = Math.cos(angle) * len * 0.5;
    const hy = Math.sin(angle) * len * 0.5;

    ctx.strokeStyle = `rgba(${rCol}, ${gCol}, ${bCol}, ${alpha.toFixed(3)})`;
    ctx.lineWidth = lw;
    ctx.lineCap = "round";
    ctx.beginPath();
    ctx.moveTo(x - hx, y - hy);
    ctx.lineTo(x + hx, y + hy);
    ctx.stroke();
  }
}

onMounted(() => {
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
