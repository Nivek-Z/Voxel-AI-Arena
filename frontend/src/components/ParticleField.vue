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

interface Particle {
  // Golden-angle concentric base coordinates (normalized)
  baseAngle: number;
  baseRadius: number;
  jitterX: number;
  jitterY: number;
  phase: number;
  orbitSpeed: number;
  thickness: number;
  lenScale: number;
  isDust: boolean;
  hueJitter: number;
}

const canvasRef = ref<HTMLCanvasElement | null>(null);
let ctx: CanvasRenderingContext2D | null = null;
let rafId = 0;
let width = 0;
let height = 0;
let dpr = 1;
let particles: Particle[] = [];

// Spring-smoothed gravitational focus
let targetX = 0.5;
let targetY = 0.48;
let focusX = 0.5;
let focusY = 0.48;
let velX = 0;
let velY = 0;
let pointerInside = false;

// Rich Antigravity-inspired spectral ring palette (cobalt -> violet -> coral crimson -> sunlit amber)
const STOPS: [number, [number, number, number]][] = [
  [0.0, [41, 102, 255]],   // Royal Cobalt Blue
  [0.24, [116, 92, 245]],  // Luminous Violet
  [0.48, [230, 68, 104]],  // Coral Rose
  [0.72, [244, 166, 42]],  // Sunlit Amber
  [0.88, [72, 134, 255]],  // Sky Cobalt
  [1.0, [41, 102, 255]],   // Wrap
];

function sampleSpectrum(tNorm: number): [number, number, number] {
  const n = ((tNorm % 1) + 1) % 1;
  let i = 0;
  while (i < STOPS.length - 2 && n > STOPS[i + 1][0]) i++;
  const [t0, c0] = STOPS[i];
  const [t1, c1] = STOPS[i + 1];
  const f = (n - t0) / Math.max(0.0001, t1 - t0);
  return [
    Math.round(c0[0] + (c1[0] - c0[0]) * f),
    Math.round(c0[1] + (c1[1] - c0[1]) * f),
    Math.round(c0[2] + (c1[2] - c0[2]) * f),
  ];
}

function seedParticles() {
  particles = [];
  let s = props.variant === "dark" ? 9187 : 2026;
  const rand = () => {
    s = (s * 1664525 + 1013904223) >>> 0;
    return s / 4294967296;
  };

  const goldenAngle = Math.PI * (3 - Math.sqrt(5));
  const capsuleCount = props.variant === "dark" ? 260 : 460;
  const dustCount = props.variant === "dark" ? 130 : 260;

  // Layer A: Structured golden-angle ring capsules (organic, evenly distributed, zero clumping)
  for (let i = 0; i < capsuleCount; i++) {
    const u = (i + 0.5) / capsuleCount;
    const baseAngle = i * goldenAngle + (rand() - 0.5) * 0.14;
    const baseRadius = props.variant === "dark"
      ? 0.14 + Math.sqrt(u) * 1.02
      : 0.24 + Math.sqrt(u) * 0.88;
    particles.push({
      baseAngle,
      baseRadius,
      jitterX: (rand() - 0.5) * 0.045,
      jitterY: (rand() - 0.5) * 0.045,
      phase: rand() * Math.PI * 2,
      orbitSpeed: (0.04 + rand() * 0.06) * (i % 2 === 0 ? 1 : -0.7),
      thickness: 1.85 + rand() * 1.25,
      lenScale: 0.72 + rand() * 0.78,
      isDust: false,
      hueJitter: (rand() - 0.5) * 0.04,
    });
  }

  // Layer B: Delicate micro-dust grains for airy atmospheric depth
  for (let i = 0; i < dustCount; i++) {
    const u = (i + 0.5) / dustCount;
    particles.push({
      baseAngle: i * goldenAngle * 1.37 + rand() * 0.5,
      baseRadius: 0.20 + Math.sqrt(u) * 1.04,
      jitterX: (rand() - 0.5) * 0.07,
      jitterY: (rand() - 0.5) * 0.07,
      phase: rand() * Math.PI * 2,
      orbitSpeed: (0.02 + rand() * 0.04) * (rand() > 0.5 ? 1 : -1),
      thickness: 0.8 + rand() * 0.65,
      lenScale: 0,
      isDust: true,
      hueJitter: (rand() - 0.5) * 0.05,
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
  if (e.clientY < rect.top - 100 || e.clientY > rect.bottom + 100) {
    pointerInside = false;
    return;
  }
  pointerInside = true;
  targetX = Math.max(0.06, Math.min(0.94, (e.clientX - rect.left) / Math.max(1, rect.width)));
  targetY = Math.max(0.06, Math.min(0.94, (e.clientY - rect.top) / Math.max(1, rect.height)));
}

function onPointerLeave() {
  pointerInside = false;
}

function draw(now: number) {
  rafId = requestAnimationFrame(draw);
  if (!ctx || width <= 1 || height <= 1) return;

  const t = now * 0.001;

  // Silky spring physics toward cursor (or gentle figure-8 breathing when idle)
  const restX = props.variant === "dark" ? 0.68 + Math.cos(t * 0.32) * 0.04 : 0.5 + Math.cos(t * 0.28) * 0.035;
  const restY = props.variant === "dark" ? 0.50 + Math.sin(t * 0.26) * 0.04 : 0.48 + Math.sin(t * 0.24) * 0.025;
  const goalX = pointerInside ? targetX : restX;
  const goalY = pointerInside ? targetY : restY;

  velX = (velX + (goalX - focusX) * 0.012) * 0.86;
  velY = (velY + (goalY - focusY) * 0.012) * 0.86;
  focusX += velX;
  focusY += velY;

  ctx.clearRect(0, 0, width, height);

  const ptrPxX = width * focusX;
  const ptrPxY = height * focusY;

  // Field center glides smoothly with cursor so the whole halo feels alive & gravitational
  const originX = props.variant === "dark"
    ? width * 0.66 + (ptrPxX - width * 0.66) * 0.34
    : width * 0.50 + (ptrPxX - width * 0.50) * 0.36;
  const originY = width > 0
    ? height * 0.49 + (ptrPxY - height * 0.49) * 0.34
    : height * 0.49;

  const rxScale = Math.max(width * 0.56, 440);
  const ryScale = Math.max(height * 0.58, 340);

  for (let i = 0; i < particles.length; i++) {
    const p = particles[i];

    // Smooth radial breathing wave rippling outward across the ring
    const ripple = Math.sin(p.baseRadius * 7.2 - t * 1.45 + p.phase * 0.4);
    const waveOffset = ripple * 0.028;

    const ang = p.baseAngle + t * p.orbitSpeed + Math.sin(t * 0.5 + p.phase) * 0.035;
    const rad = p.baseRadius + waveOffset;

    let x = originX + (Math.cos(ang) * rad + p.jitterX) * rxScale;
    let y = originY + (Math.sin(ang) * rad + p.jitterY) * ryScale;

    if (x < -24 || x > width + 24 || y < -24 || y > height + 24) continue;

    // Gravitational deflection & elongation relative to live focus point
    const dx = x - ptrPxX;
    const dy = y - ptrPxY;
    const dist = Math.hypot(dx, dy) || 1;
    const ringCrest = Math.exp(-Math.pow((dist - 240) / 185, 2));
    const nearPush = Math.exp(-Math.pow(dist / 130, 2));

    // Gentle outward swell near pointer
    x += (dx / dist) * nearPush * 26;
    y += (dy / dist) * nearPush * 26;

    const radialAngle = Math.atan2(y - ptrPxY, x - ptrPxX);

    if (props.variant === "dark") {
      // Dark CTA banner: luminous cobalt & ice blue particles, dimmer behind left text
      const leftClear = Math.max(0.18, Math.min(1, (x - width * 0.14) / (width * 0.38)));
      const alpha = (p.isDust ? 0.32 : 0.42 + ringCrest * 0.52 + ripple * 0.1) * leftClear;
      if (alpha <= 0.03) continue;

      const blueMix = 0.5 + 0.5 * ripple;
      const rCol = Math.round(52 + blueMix * 56);
      const gCol = Math.round(124 + blueMix * 52);
      const bCol = 255;

      if (p.isDust) {
        ctx.fillStyle = `rgba(${rCol}, ${gCol}, ${bCol}, ${Math.min(0.75, alpha).toFixed(3)})`;
        ctx.beginPath();
        ctx.arc(x, y, p.thickness, 0, Math.PI * 2);
        ctx.fill();
      } else {
        const len = (2.8 + ringCrest * 6.8 + Math.max(0, ripple) * 2.0) * p.lenScale;
        const hx = Math.cos(radialAngle) * len * 0.5;
        const hy = Math.sin(radialAngle) * len * 0.5;
        ctx.strokeStyle = `rgba(${rCol}, ${gCol}, ${bCol}, ${Math.min(0.95, alpha).toFixed(3)})`;
        ctx.lineWidth = p.thickness * (0.85 + ringCrest * 0.32);
        ctx.lineCap = "round";
        ctx.beginPath();
        ctx.moveTo(x - hx, y - hy);
        ctx.lineTo(x + hx, y + hy);
        ctx.stroke();
      }
      continue;
    }

    // Light Hero: keep crisp pure-white sanctuary behind centered headline & buttons
    const cDx = (x - width * 0.5) / Math.max(width * 0.31, 250);
    const cDy = (y - height * 0.47) / Math.max(height * 0.27, 155);
    const centerDist = Math.hypot(cDx, cDy);
    const innerMask = Math.max(0, Math.min(1, (centerDist - 0.66) / 0.44));
    const outerMask = Math.max(0.08, Math.min(1, 1.55 - centerDist * 0.34));
    const mask = innerMask * outerMask;
    if (mask < 0.03) continue;

    // Color flows smoothly around the halo (blue top-left -> violet -> rose -> amber bottom-right)
    const colorTheta = Math.atan2(y - height * 0.46, x - width * 0.5);
    const normHue = ((colorTheta + Math.PI * 1.15) / (Math.PI * 2)) + p.hueJitter;
    const [cr, cg, cb] = sampleSpectrum(normHue);

    if (p.isDust) {
      const alpha = mask * (0.28 + ringCrest * 0.36);
      ctx.fillStyle = `rgba(${cr}, ${cg}, ${cb}, ${alpha.toFixed(3)})`;
      ctx.beginPath();
      ctx.arc(x, y, p.thickness, 0, Math.PI * 2);
      ctx.fill();
    } else {
      // Plump rounded capsules that swell cleanly on the luminous halo ridge
      const ridgeBoost = 0.52 + ringCrest * 0.44 + Math.max(0, ripple) * 0.14;
      const alpha = Math.min(0.94, mask * ridgeBoost);
      const len = (2.6 + ringCrest * 6.4 + Math.max(0, ripple) * 1.8) * p.lenScale;
      const hx = Math.cos(radialAngle) * len * 0.5;
      const hy = Math.sin(radialAngle) * len * 0.5;

      ctx.strokeStyle = `rgba(${cr}, ${cg}, ${cb}, ${alpha.toFixed(3)})`;
      ctx.lineWidth = p.thickness * (0.85 + ringCrest * 0.35);
      ctx.lineCap = "round";
      ctx.beginPath();
      ctx.moveTo(x - hx, y - hy);
      ctx.lineTo(x + hx, y + hy);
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
