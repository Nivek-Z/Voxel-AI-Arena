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
  depth: number; // 0.35..1.0 parallax & volumetric size depth
  sizeVar: number;
  lenVar: number;
  angleOffset: number;
}

const canvasRef = ref<HTMLCanvasElement | null>(null);
let ctx: CanvasRenderingContext2D | null = null;
let rafId = 0;
let width = 0;
let height = 0;
let dpr = 1;
let dots: GridDot[] = [];

// Smooth zero-gravity spring physics for ring focus
let targetX = 0;
let targetY = 0;
let ringX = 0;
let ringY = 0;
let velX = 0;
let velY = 0;
let hasPointer = false;

// Smooth 2D value noise for organic aurora-like contour deformation (never rigid geometric symmetry)
function hash2(ix: number, iy: number): number {
  const n = Math.sin(ix * 127.1 + iy * 311.7) * 43758.5453123;
  return n - Math.floor(n);
}

function noise2D(x: number, y: number): number {
  const ix = Math.floor(x);
  const iy = Math.floor(y);
  const fx = x - ix;
  const fy = y - iy;
  const ux = fx * fx * (3 - 2 * fx);
  const uy = fy * fy * (3 - 2 * fy);
  const a = hash2(ix, iy);
  const b = hash2(ix + 1, iy);
  const c = hash2(ix, iy + 1);
  const d = hash2(ix + 1, iy + 1);
  return a + (b - a) * ux + (c - a) * uy + (a - b - c + d) * ux * uy;
}

// Pure luminous color wheel (ZERO muddy blue->yellow RGB brown crossover!)
// Flows smoothly: Cobalt -> Electric Indigo -> Violet -> Rose -> Coral Tangerine -> Amber -> Soft Pink -> Periwinkle -> Cobalt
const SPECTRUM: [number, [number, number, number]][] = [
  [0.0, [42, 108, 250]],   // Royal Cobalt Blue
  [0.24, [58, 120, 252]],  // Luminous Sky Cobalt
  [0.40, [118, 92, 246]],  // Vivid Indigo Violet
  [0.54, [212, 74, 152]],  // Orchid Rose
  [0.66, [238, 86, 98]],   // Coral Red
  [0.77, [246, 162, 52]],  // Sunlit Amber
  [0.86, [238, 102, 146]], // Soft Rose Bridge (prevents muddy brown!)
  [0.93, [104, 114, 248]], // Periwinkle Bridge
  [1.0, [42, 108, 250]],   // Wrap to Royal Cobalt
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

  const spacing = props.variant === "dark" ? 34 : 31;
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
      const jx = (rand() - 0.5) * spacing * 0.74;
      const jy = (rand() - 0.5) * spacing * 0.74;
      // Volumetric depth stratification (foreground plump capsules + midground + delicate background dust)
      const depth = 0.36 + Math.pow(rand(), 0.72) * 0.64;
      dots.push({
        hx: offsetX + c * spacing + hexShift + jx,
        hy: offsetY + r * spacing + jy,
        phase: rand() * Math.PI * 2,
        depth,
        sizeVar: 0.85 + rand() * 0.32,
        lenVar: 0.78 + rand() * 0.44,
        angleOffset: (rand() - 0.5) * 0.14,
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

  // Weightless organic idle center drift + spring-damped cursor inertia
  const idleX = (props.variant === "dark" ? width * 0.68 : width * 0.5) + Math.sin(t * 0.37) * 32 + Math.cos(t * 0.21) * 14;
  const idleY = height * 0.48 + Math.cos(t * 0.31) * 22 + Math.sin(t * 0.19) * 10;
  const gx = hasPointer ? targetX : idleX;
  const gy = hasPointer ? targetY : idleY;

  // Smooth spring-damped momentum (gives antigravity floating weightlessness)
  velX = (velX + (gx - ringX) * 0.011) * 0.85;
  velY = (velY + (gy - ringY) * 0.011) * 0.85;
  ringX += velX;
  ringY += velY;

  ctx.clearRect(0, 0, width, height);

  // Asymmetric organic breath cycle (deep slow inhale -> gentle linger -> calm exhale, ~5.8s cycle)
  const rawSin = Math.sin(t * 1.08);
  const breath = rawSin + 0.22 * Math.sin(t * 2.16 - 0.5); // organic non-sinusoidal breath shape
  const breathR = breath * 42;
  const breathSwell = 0.80 + 0.26 * (0.5 + 0.5 * breath);

  // Continuous outward-traveling radial breath wave (sweeps from inner edge -> outer halo every ~3.8s)
  const pulsePhase = (t * 0.28) % 1; // 0..1 repeating radial pulse
  const maxRing = props.variant === "dark"
    ? Math.min(width * 0.25, height * 0.56, 230)
    : Math.min(width * 0.24, height * 0.35, 270);
  const pulseRadius = maxRing * (0.45 + pulsePhase * 1.15);
  const pulseStrength = Math.sin(pulsePhase * Math.PI); // fades smoothly in at start and out at outer edge

  const baseR = maxRing + breathR;
  const bandWidth = (props.variant === "dark" ? 96 : 92) * (0.90 + 0.14 * breath);

  for (let i = 0; i < dots.length; i++) {
    const d = dots[i];

    // Smooth organic 2D flow drift on each anchor (kelp/zero-gravity float scaled by depth)
    const nFlow = noise2D(d.hx * 0.0045 + t * 0.22, d.hy * 0.0045 - t * 0.18);
    const flowAng = nFlow * Math.PI * 2;
    const floatAmp = (2.2 + d.depth * 3.4);
    const bx = d.hx + Math.cos(flowAng + d.phase * 0.3) * floatAmp;
    const by = d.hy + Math.sin(flowAng + d.phase * 0.3) * floatAmp;

    const dx = bx - ringX;
    const dy = by - ringY;
    const dist = Math.hypot(dx, dy) || 1;
    const angle = Math.atan2(dy, dx);

    // Organic 2D-noise modulated contour (living fluid halo, never a mechanical compass circle)
    const nContour = noise2D(Math.cos(angle) * 1.2 + t * 0.32, Math.sin(angle) * 1.2 - t * 0.26) - 0.5;
    const organicR =
      baseR +
      nContour * 92 +
      Math.sin(angle * 2 + t * 0.72) * 18;

    const deltaR = dist - organicR;
    const primaryBand = Math.exp(-(deltaR * deltaR) / (2 * bandWidth * bandWidth));

    // Secondary soft traveling breath ripple passing radially across the ring
    const dPulse = dist - pulseRadius;
    const travelWave = Math.exp(-(dPulse * dPulse) / (2 * 64 * 64)) * pulseStrength * 0.42;

    const band = Math.min(1, (primaryBand * breathSwell + travelWave * primaryBand * 1.45));

    // Volumetric radial breathing displacement (stronger on foreground depth particles!)
    const radialPush = (primaryBand * (12 + breath * 8) + travelWave * 11) * (0.55 + d.depth * 0.65);
    const x = bx + (dx / dist) * radialPush;
    const y = by + (dy / dist) * radialPush;

    // Gentle organic orientation tilt influenced by flow noise & cursor velocity wake
    const tilt = angle + d.angleOffset + (nFlow - 0.5) * 0.24;

    if (props.variant === "dark") {
      if (band < 0.06) {
        ctx.fillStyle = `rgba(120, 155, 220, ${(0.09 + d.depth * 0.08).toFixed(3)})`;
        ctx.beginPath();
        ctx.arc(x, y, 0.7 + d.depth * 0.35, 0, Math.PI * 2);
        ctx.fill();
      } else {
        const depthScale = 0.58 + d.depth * 0.56;
        const len = (0.2 + band * 2.4) * d.lenVar * depthScale;
        const lw = (1.5 + band * 1.85) * d.sizeVar * depthScale;
        const alpha = Math.min(0.95, (0.14 + band * 0.80) * (0.62 + d.depth * 0.42));
        const hx = Math.cos(tilt) * len * 0.5;
        const hy = Math.sin(tilt) * len * 0.5;

        ctx.strokeStyle = `rgba(68, 136, 255, ${alpha.toFixed(3)})`;
        ctx.lineWidth = lw;
        ctx.lineCap = "round";
        ctx.beginPath();
        ctx.moveTo(x - hx, y - hy);
        ctx.lineTo(x + hx, y + hy);
        ctx.stroke();
      }
      continue;
    }

    // Light Hero: whisper-faint ambient micro-dots outside/inside; plump volumetric capsules on the breathing ring
    if (band < 0.055) {
      ctx.fillStyle = `rgba(155, 165, 185, ${(0.10 + d.depth * 0.09).toFixed(3)})`;
      ctx.beginPath();
      ctx.arc(x, y, 0.65 + d.depth * 0.35, 0, Math.PI * 2);
      ctx.fill();
      continue;
    }

    // Clean luminous spectrum slowly rotating around the halo (zero muddy midtones!)
    const hueNorm = (angle + Math.PI * 0.85) / (Math.PI * 2) + t * 0.022 + (nContour * 0.06);
    const [rCol, gCol, bCol] = sampleRingColor(hueNorm);

    // Depth-layered plump rounded droplets/capsules (foreground lush & crisp, background delicate)
    const depthScale = 0.55 + d.depth * 0.60;
    const len = (0.2 + band * 2.25) * d.lenVar * depthScale;
    const lw = (1.55 + band * 1.95) * d.sizeVar * depthScale;
    const alpha = Math.min(0.94, (0.12 + band * 0.82) * (0.58 + d.depth * 0.46));

    const hx = Math.cos(tilt) * len * 0.5;
    const hy = Math.sin(tilt) * len * 0.5;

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
