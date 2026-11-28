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
  hx: number;
  hy: number;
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

// Smoothly damped ring center (tracks cursor softly; breathes organically even when idle)
let targetX = 0;
let targetY = 0;
let ringX = 0;
let ringY = 0;
let hasPointer = false;

// Luminous Google-inspired spectral gradient: dominant cobalt sweeping into violet, coral rose & warm amber
const SPECTRUM: [number, [number, number, number]][] = [
  [0.0, [43, 108, 246]],   // Cobalt Blue
  [0.38, [56, 118, 250]],  // Luminous Blue
  [0.56, [126, 94, 232]],  // Soft Violet
  [0.72, [226, 78, 110]],  // Coral Rose
  [0.86, [242, 178, 58]],  // Warm Amber
  [1.0, [43, 108, 246]],   // Wrap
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

  const spacing = props.variant === "dark" ? 36 : 33;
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
      const hexShift = (r % 2) * (spacing * 0.5);
      const jx = (rand() - 0.5) * spacing * 0.72;
      const jy = (rand() - 0.5) * spacing * 0.72;
      dots.push({
        hx: offsetX + c * spacing + hexShift + jx,
        hy: offsetY + r * spacing + jy,
        phase: rand() * Math.PI * 2,
        sizeVar: 0.84 + rand() * 0.34,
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

  // Living idle breathing motion: center drifts softly in a slow weightless figure-8
  const idleX = (props.variant === "dark" ? width * 0.68 : width * 0.5) + Math.cos(t * 0.42) * 34;
  const idleY = height * 0.48 + Math.sin(t * 0.34) * 24;
  const gx = hasPointer ? targetX : idleX;
  const gy = hasPointer ? targetY : idleY;

  ringX += (gx - ringX) * 0.055;
  ringY += (gy - ringY) * 0.055;

  ctx.clearRect(0, 0, width, height);

  // Noticeable, tranquil global inhale/exhale cycle (~6.5s period) even when cursor is completely still
  const breathCycle = Math.sin(t * 0.96);
  const breathRadiusShift = breathCycle * 36 + Math.sin(t * 1.92 + 0.7) * 9;
  const breathPulse = 0.84 + 0.22 * Math.sin(t * 0.96 - 0.3);

  // Compact ring radius matching antigravity.google proportions
  const baseR =
    (props.variant === "dark"
      ? Math.min(width * 0.25, height * 0.56, 235)
      : Math.min(width * 0.24, height * 0.36, 275)) + breathRadiusShift;
  const bandWidth = (props.variant === "dark" ? 102 : 98) * (0.92 + 0.12 * breathCycle);

  for (let i = 0; i < dots.length; i++) {
    const d = dots[i];

    // Gentle living float on each stationary anchor dot
    const bx = d.hx + Math.sin(t * 0.9 + d.phase) * 2.4;
    const by = d.hy + Math.cos(t * 0.8 + d.phase * 1.25) * 2.4;

    const dx = bx - ringX;
    const dy = by - ringY;
    const dist = Math.hypot(dx, dy) || 1;
    const angle = Math.atan2(dy, dx);

    // Multi-harmonic undulating organic contour (so the ring breathes like an aurora even at rest)
    const organicR =
      baseR +
      Math.sin(angle * 2 + t * 0.85) * 28 +
      Math.cos(angle * 3 - t * 0.65) * 18 +
      Math.sin(angle * 4 + t * 1.1) * 9;

    const deltaR = dist - organicR;
    const rawBand = Math.exp(-(deltaR * deltaR) / (2 * bandWidth * bandWidth));

    // Soft traveling radial wave across the band so particles shimmer & breathe continuously
    const shimmer = 0.86 + 0.18 * Math.sin(dist * 0.028 - t * 2.2 + d.phase * 0.35);
    const band = Math.min(1, rawBand * breathPulse * shimmer);

    // Subtle radial breathing push
    const push = band * (7.5 + breathCycle * 3.0);
    const x = bx + (dx / dist) * push;
    const y = by + (dy / dist) * push;

    if (props.variant === "dark") {
      if (band < 0.07) {
        ctx.fillStyle = "rgba(120, 155, 220, 0.14)";
        ctx.beginPath();
        ctx.arc(x, y, 0.9, 0, Math.PI * 2);
        ctx.fill();
      } else {
        // Plump, rounded short capsules (never thin needles!)
        const len = (0.3 + band * 2.55) * d.lenVar;
        const lw = (1.55 + band * 1.65) * d.sizeVar;
        const alpha = 0.18 + band * 0.76;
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

    // Light Hero: whisper-faint micro-dots outside/inside, plump short colorful capsules on the breathing ring
    if (band < 0.06) {
      ctx.fillStyle = "rgba(155, 165, 185, 0.17)";
      ctx.beginPath();
      ctx.arc(x, y, 0.85, 0, Math.PI * 2);
      ctx.fill();
      continue;
    }

    const hueNorm = (angle + Math.PI * 0.92) / (Math.PI * 2) + t * 0.025;
    const [rCol, gCol, bCol] = sampleRingColor(hueNorm);

    // Plump, rounded short grains: stroke segment 0.3–2.6px + round caps ~2.6–3.2px thick -> ~1.7:1 pill ratio
    const len = (0.25 + band * 2.45) * d.lenVar;
    const lw = (1.55 + band * 1.65) * d.sizeVar;
    const alpha = Math.min(0.92, 0.15 + band * 0.77);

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
