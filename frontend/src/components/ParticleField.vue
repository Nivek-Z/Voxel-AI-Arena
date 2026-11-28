<template>
  <canvas ref="canvasRef" class="particle-canvas" aria-hidden="true"></canvas>
</template>

<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from "vue";
import fishClosedUrl from "../assets/fish-closed.png";
import fishOpenUrl from "../assets/fish-open.png";

const props = withDefaults(
  defineProps<{
    variant?: "hero" | "dark";
    showFish?: boolean;
  }>(),
  {
    variant: "hero",
    showFish: false,
  }
);

interface GridDot {
  hx: number;
  hy: number;
  phase: number;
  depth: number;
  sizeVar: number;
  lenVar: number;
  angleOffset: number;
  // Interactive suction physics (ONLY activated when user's cursor ring guides particles near BigFatFish's mouth!)
  suckX: number;
  suckY: number;
  suckVx: number;
  suckVy: number;
  captured: boolean;
  suckColor: [number, number, number];
  swallowFade: number; // 1 = normal, 0 = just swallowed -> quietly regrows at home spot
}

const canvasRef = ref<HTMLCanvasElement | null>(null);
let ctx: CanvasRenderingContext2D | null = null;
let rafId = 0;
let width = 0;
let height = 0;
let dpr = 1;
let dots: GridDot[] = [];

// Pure-white-ground watercolor sprites (0 cutout edges on #FFFFFF!)
let imgClosed: HTMLImageElement | null = null;
let imgOpen: HTMLImageElement | null = null;
let closedReady = false;
let openReady = false;
let fishOpenAmount = 0;

// Easter-egg state: hidden by default (suction still active!), 5 clicks in suction zone toggles reveal
let fishRevealed = false;
let fishReveal = 0; // 0 = completely hidden, 1 = fully revealed
let suctionClickCount = 0;
let lastSuctionClickMs = 0;

// Gradual growth as BigFatFish eats cursor-guided particles (slowly swells to burst the whole hero!)
let growthProgress = 0; // 0 -> ~1.12 over ~60s of continuous feeding
let fishScale = 1;
let gulpPulse = 0;

// Cached live geometry for click hit-testing in the suction zone
let lastMouthX = 150;
let lastMouthY = 760;
let lastFishW = 240;
let lastFishH = 160;
let lastFishX = 36;
let lastFishY = 620;

// Smooth zero-gravity spring physics for the Antigravity breathing halo
let targetX = 0;
let targetY = 0;
let ringX = 0;
let ringY = 0;
let velX = 0;
let velY = 0;
let hasPointer = false;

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

// Pure luminous Antigravity color wheel
const SPECTRUM: [number, [number, number, number]][] = [
  [0.0, [42, 108, 250]],
  [0.24, [58, 120, 252]],
  [0.40, [118, 92, 246]],
  [0.54, [212, 74, 152]],
  [0.66, [238, 86, 98]],
  [0.77, [246, 162, 52]],
  [0.86, [238, 102, 146]],
  [0.93, [104, 114, 248]],
  [1.0, [42, 108, 250]],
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
      const depth = 0.36 + Math.pow(rand(), 0.72) * 0.64;
      dots.push({
        hx: offsetX + c * spacing + hexShift + jx,
        hy: offsetY + r * spacing + jy,
        phase: rand() * Math.PI * 2,
        depth,
        sizeVar: 0.85 + rand() * 0.32,
        lenVar: 0.78 + rand() * 0.44,
        angleOffset: (rand() - 0.5) * 0.14,
        suckX: 0,
        suckY: 0,
        suckVx: 0,
        suckVy: 0,
        captured: false,
        suckColor: [68, 128, 250],
        swallowFade: 1,
      });
    }
  }
}

function loadFishSprites() {
  if (!props.showFish || props.variant !== "hero") return;
  imgClosed = new Image();
  imgClosed.onload = () => {
    closedReady = true;
  };
  imgClosed.src = fishClosedUrl;

  imgOpen = new Image();
  imgOpen.onload = () => {
    openReady = true;
  };
  imgOpen.src = fishOpenUrl;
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

function onPointerDown(e: PointerEvent) {
  if (!props.showFish || props.variant !== "hero" || width < 680) return;
  if (e.button !== 0) return;
  const targetEl = e.target as HTMLElement | null;
  if (targetEl?.closest("a, button, input, textarea, select")) return;

  const canvas = canvasRef.value;
  if (!canvas) return;
  const rect = canvas.getBoundingClientRect();
  const cx = e.clientX - rect.left;
  const cy = e.clientY - rect.top;
  if (cx < 0 || cx > width || cy < 0 || cy > height) return;

  // Hit-test the live suction zone around her mouth (plus her visible face & original bottom-left spot when revealed)
  const mouthHitRadius = Math.max(115, Math.min(280, lastFishW * 0.46));
  const inMouthZone = Math.hypot(cx - lastMouthX, cy - lastMouthY) <= mouthHitRadius;
  const origBaseW = Math.min(254, Math.max(182, width * 0.175));
  const origMouthX = Math.max(22, width * 0.028) + origBaseW * 0.45;
  const origMouthY = height - 22 - origBaseW * (162 / 244) * 0.065;
  const inOriginSpot = Math.hypot(cx - origMouthX, cy - origMouthY) <= 115;
  const headCx = lastFishX + lastFishW * 0.45;
  const headCy = lastFishY + lastFishH * 0.68;
  const inVisibleFace =
    fishRevealed &&
    Math.hypot((cx - headCx) / (lastFishW * 0.46), (cy - headCy) / (lastFishH * 0.48)) <= 1.0;

  if (!inMouthZone && !inOriginSpot && !inVisibleFace) return;

  const now = performance.now();
  if (now - lastSuctionClickMs > 4500) {
    suctionClickCount = 0;
  }
  suctionClickCount += 1;
  lastSuctionClickMs = now;

  if (suctionClickCount >= 5) {
    fishRevealed = !fishRevealed;
    suctionClickCount = 0;
  }
}

let lastTime = 0;

function draw(now: number) {
  rafId = requestAnimationFrame(draw);
  if (!ctx || width <= 1 || height <= 1) return;

  const dt = lastTime ? Math.min(0.05, (now - lastTime) / 1000) : 0.016;
  lastTime = now;
  const t = now * 0.001;

  // Exact checkpoint Antigravity breathing & spring cursor follow
  const idleX = (props.variant === "dark" ? width * 0.68 : width * 0.5) + Math.sin(t * 0.37) * 32 + Math.cos(t * 0.21) * 14;
  const idleY = height * 0.48 + Math.cos(t * 0.31) * 22 + Math.sin(t * 0.19) * 10;
  const gx = hasPointer ? targetX : idleX;
  const gy = hasPointer ? targetY : idleY;

  velX = (velX + (gx - ringX) * 0.018) * 0.84;
  velY = (velY + (gy - ringY) * 0.018) * 0.84;
  ringX += velX;
  ringY += velY;

  ctx.clearRect(0, 0, width, height);

  // Easter-egg BigFatFish: suction is ALWAYS active in bottom-left; visual face is hidden by default
  // and gently fades in/out on 5 clicks in the suction zone. Eating particles gradually grows her!
  const fishActive = props.showFish && props.variant === "hero" && width >= 680;
  const baseFishW = Math.min(254, Math.max(182, width * 0.175));
  const baseFishH = baseFishW * (162 / 244);
  const baseFishX = Math.max(22, width * 0.028);

  const revealTarget = fishRevealed ? 1 : 0;
  fishReveal += (revealTarget - fishReveal) * (1 - Math.exp(-dt * 2.1));
  if (Math.abs(revealTarget - fishReveal) < 0.002) fishReveal = revealTarget;

  // Dynamic maxScale ensures she slowly swells to fill & burst the entire Hero viewport on any screen
  const maxScale = Math.max(6.2, (width * 1.42) / baseFishW, (height * 1.42) / baseFishH);
  const targetScale = 1 + (maxScale - 1) * Math.min(1.12, growthProgress);
  fishScale += (targetScale - fishScale) * Math.min(1, dt * 3.2);
  gulpPulse *= Math.exp(-dt * 6.5);

  const growT = Math.min(1, (fishScale - 1) / Math.max(0.5, maxScale - 1));
  const fishW = baseFishW * fishScale;
  const fishH = baseFishH * fishScale;
  const centerX = (width - fishW) * 0.5;
  const fishX = baseFishX + (centerX - baseFishX) * Math.pow(growT, 0.72);
  const fishY = height - fishH - 22 * (1 - growT * 0.5);
  // Exact center of her "O" mouth in the 244x162 sprite (nx ≈ 0.45, ny ≈ 0.935)
  const mouthX = fishX + fishW * 0.45;
  const mouthY = Math.min(height - 26, fishY + fishH * 0.935);

  lastMouthX = mouthX;
  lastMouthY = mouthY;
  lastFishW = fishW;
  lastFishH = fishH;
  lastFishX = fishX;
  lastFishY = fishY;

  // Exact checkpoint Antigravity breathing parameters
  const rawSin = Math.sin(t * 1.08);
  const breath = rawSin + 0.22 * Math.sin(t * 2.16 - 0.5);
  const breathR = breath * 42;
  const breathSwell = 0.80 + 0.26 * (0.5 + 0.5 * breath);

  const pulsePhase = (t * 0.28) % 1;
  const maxRing = props.variant === "dark"
    ? Math.min(width * 0.25, height * 0.56, 230)
    : Math.min(width * 0.24, height * 0.35, 270);
  const pulseRadius = maxRing * (0.45 + pulsePhase * 1.15);
  const pulseStrength = Math.sin(pulsePhase * Math.PI);

  const baseR = maxRing + breathR;
  const bandWidth = (props.variant === "dark" ? 96 : 92) * (0.90 + 0.14 * breath);

  // 1. Draw paper-integrated watercolor BigFatFish ONLY when revealed (fishReveal > 0.004)
  if (fishActive && fishReveal > 0.004 && closedReady && imgClosed) {
    const gentleBob = Math.sin(t * 0.9) * (1.6 + growT * 2.5) - fishOpenAmount * (3.0 + growT * 4.0);
    const revealRise = (1 - fishReveal) * 16;
    const revealScale = 0.94 + 0.06 * fishReveal;
    const sc = revealScale * (1 + fishOpenAmount * 0.018 + gulpPulse * 0.016);
    const dw = fishW * sc;
    const dh = fishH * sc;
    const dxDraw = fishX - (dw - fishW) * 0.5;
    const dyDraw = fishY + gentleBob + revealRise - (dh - fishH) * 0.5;

    ctx.save();
    if (openReady && imgOpen && fishOpenAmount > 0.01) {
      if (fishReveal >= 0.98) {
        // Full opacity: exact linear interpolation keeps outer #FFFFFF pixels 100% pure white
        ctx.globalAlpha = 1;
        ctx.drawImage(imgClosed, dxDraw, dyDraw, dw, dh);
        ctx.globalAlpha = Math.min(1, fishOpenAmount);
        ctx.drawImage(imgOpen, dxDraw, dyDraw, dw, dh);
      } else {
        // Partial reveal fade-in/out: crossfade cleanly without exceeding fishReveal
        ctx.globalAlpha = fishReveal * (1 - fishOpenAmount);
        ctx.drawImage(imgClosed, dxDraw, dyDraw, dw, dh);
        ctx.globalAlpha = fishReveal * fishOpenAmount;
        ctx.drawImage(imgOpen, dxDraw, dyDraw, dw, dh);
      }
    } else {
      ctx.globalAlpha = fishReveal;
      ctx.drawImage(imgClosed, dxDraw, dyDraw, dw, dh);
    }

    // Subtle luminous micro-pull inside her open "O" mouth ONLY while actively feeding & revealed
    if (fishOpenAmount > 0.16) {
      const mGlowR = Math.min(140, fishW * 0.095) * fishOpenAmount;
      const mGlow = ctx.createRadialGradient(
        mouthX,
        mouthY + gentleBob + revealRise,
        0,
        mouthX,
        mouthY + gentleBob + revealRise,
        mGlowR
      );
      mGlow.addColorStop(0, `rgba(92, 118, 248, ${(0.18 * fishOpenAmount * fishReveal).toFixed(3)})`);
      mGlow.addColorStop(0.55, `rgba(176, 98, 238, ${(0.07 * fishOpenAmount * fishReveal).toFixed(3)})`);
      mGlow.addColorStop(1, "rgba(255, 255, 255, 0)");
      ctx.fillStyle = mGlow;
      ctx.beginPath();
      ctx.arc(mouthX, mouthY + gentleBob + revealRise, mGlowR, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.restore();
  }

  // 2. Unified Antigravity stationary-grid particle field:
  //    ZERO fake spawning particles near her! ONLY grid particles lit by the user's cursor halo
  //    that reach the suction zone get latched, smoothly curve in, and get eaten!
  let activeFeedingScore = 0;
  let capturedCount = 0;
  const baseCaptureRadius = Math.max(280, baseFishW * 1.28);
  const captureRadius = Math.min(
    Math.max(width, height) * 0.68,
    baseCaptureRadius * (1 + (fishScale - 1) * 0.28)
  );
  const swallowRadius = Math.min(46, 13 + (fishScale - 1) * 5.2);
  const pointerNearFish =
    hasPointer && Math.hypot(targetX - mouthX, targetY - mouthY) < Math.max(560, captureRadius * 1.75);

  for (let i = 0; i < dots.length; i++) {
    const d = dots[i];

    // Quietly regrow swallowed dots back at their original home spot (invisible until regrown)
    if (d.swallowFade < 1) {
      d.swallowFade = Math.min(1, d.swallowFade + dt * 0.52);
    }

    const nFlow = noise2D(d.hx * 0.0045 + t * 0.22, d.hy * 0.0045 - t * 0.18);
    const flowAng = nFlow * Math.PI * 2;
    const floatAmp = 2.2 + d.depth * 3.4;
    const bx = d.hx + Math.cos(flowAng + d.phase * 0.3) * floatAmp;
    const by = d.hy + Math.sin(flowAng + d.phase * 0.3) * floatAmp;

    const dx = bx - ringX;
    const dy = by - ringY;
    const dist = Math.hypot(dx, dy) || 1;
    const angle = Math.atan2(dy, dx);

    const nContour = noise2D(Math.cos(angle) * 1.2 + t * 0.32, Math.sin(angle) * 1.2 - t * 0.26) - 0.5;
    const organicR = baseR + nContour * 92 + Math.sin(angle * 2 + t * 0.72) * 18;

    const deltaR = dist - organicR;
    const primaryBand = Math.exp(-(deltaR * deltaR) / (2 * bandWidth * bandWidth));
    const dPulse = dist - pulseRadius;
    const travelWave = Math.exp(-(dPulse * dPulse) / (2 * 64 * 64)) * pulseStrength * 0.42;

    const band = Math.min(1, primaryBand * breathSwell + travelWave * primaryBand * 1.45);
    const radialPush = (primaryBand * (12 + breath * 8) + travelWave * 11) * (0.55 + d.depth * 0.65);

    const baseX = bx + (dx / dist) * radialPush;
    const baseY = by + (dy / dist) * radialPush;

    const hueNorm = (angle + Math.PI * 0.85) / (Math.PI * 2) + t * 0.022 + nContour * 0.06;
    const ringCol = sampleRingColor(hueNorm);

    let isBeingSucked = false;
    let suckFactor = 0;

    if (fishActive) {
      const curX = baseX + d.suckX;
      const curY = baseY + d.suckY;
      const mdx = mouthX - curX;
      const mdy = mouthY - curY;
      const mDist = Math.hypot(mdx, mdy) || 1;

      // Latch ONLY dots illuminated by the user's cursor ring that enter her mouth capture zone
      const cursorLit = hasPointer && band > 0.13;
      if (!d.captured && cursorLit && mDist < captureRadius && d.swallowFade > 0.85) {
        d.captured = true;
        d.suckColor = ringCol;
      }

      // Release latched particles cleanly if the user moves their cursor far away
      if (d.captured && !pointerNearFish && mDist > 120) {
        d.captured = false;
      }

      if (d.captured) {
        isBeingSucked = true;
        capturedCount++;
        suckFactor = Math.pow(Math.max(0, 1 - mDist / captureRadius), 1.15);
        activeFeedingScore += 0.25 + suckFactor;

        // Smooth curved gravitational pull straight into her open "O" mouth
        const pullAccel = (260 + 680 * suckFactor) * (0.75 + d.depth * 0.45);
        const dirX = mdx / mDist;
        const dirY = mdy / mDist;
        // Graceful swirl that straightens right as it dives into her mouth
        const swirl = 0.34 * (1 - suckFactor);
        d.suckVx += (dirX - dirY * swirl) * pullAccel * dt;
        d.suckVy += (dirY + dirX * swirl) * pullAccel * dt;
        d.suckVx *= 0.90;
        d.suckVy *= 0.90;
        d.suckX += d.suckVx * dt;
        d.suckY += d.suckVy * dt;

        // Swallowed right inside her open "O" mouth!
        if (mDist < swallowRadius) {
          d.captured = false;
          d.suckX = 0;
          d.suckY = 0;
          d.suckVx = 0;
          d.suckVy = 0;
          d.swallowFade = 0;
          // Gradually grow BigFatFish as she eats (~60-75s of continuous feeding to slowly burst the whole page!)
          // Scale-normalized increment prevents runaway exponential explosion as captureRadius grows.
          if (fishRevealed || fishReveal > 0.25) {
            growthProgress = Math.min(1.12, growthProgress + 1 / (2800 + fishScale * 1350));
            gulpPulse = Math.min(1, gulpPulse + 0.10);
          } else {
            // Subtle tiny nibble growth while hidden, capped so hidden suction stays tidy
            growthProgress = Math.min(0.03, growthProgress + 1 / 5000);
          }
          continue;
        }
      } else if (Math.abs(d.suckX) > 0.1 || Math.abs(d.suckY) > 0.1) {
        // Elastic spring back cleanly to home grid spot when released
        d.suckVx = (d.suckVx - d.suckX * 10 * dt) * 0.86;
        d.suckVy = (d.suckVy - d.suckY * 10 * dt) * 0.86;
        d.suckX += d.suckVx * dt;
        d.suckY += d.suckVy * dt;
      } else {
        d.suckX = 0;
        d.suckY = 0;
        d.suckVx = 0;
        d.suckVy = 0;
      }
    }

    const x = baseX + d.suckX;
    const y = baseY + d.suckY;

    // Keep faint unlit ambient dust off her face ONLY when revealed & still compact
    // (Never hide cursor-lit ring particles or captured particles, and never create a ghost silhouette when hidden!)
    if (fishActive && fishReveal > 0.2 && fishScale < 2.2 && !isBeingSucked && band < 0.08) {
      const headCx = fishX + fishW * 0.45;
      const headCy = fishY + fishH * 0.56;
      if (Math.hypot((x - headCx) / (fishW * 0.44), (y - headCy) / (fishH * 0.54)) < 0.96) {
        continue;
      }
    }

    let tilt = angle + d.angleOffset + (nFlow - 0.5) * 0.24;
    if (isBeingSucked) {
      const speed = Math.hypot(d.suckVx, d.suckVy);
      tilt = speed > 10 ? Math.atan2(d.suckVy, d.suckVx) : Math.atan2(mouthY - y, mouthX - x);
    }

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

    if (band < 0.055 && !isBeingSucked) {
      ctx.fillStyle = `rgba(155, 165, 185, ${((0.10 + d.depth * 0.09) * d.swallowFade).toFixed(3)})`;
      ctx.beginPath();
      ctx.arc(x, y, 0.65 + d.depth * 0.35, 0, Math.PI * 2);
      ctx.fill();
      continue;
    }

    const [rCol, gCol, bCol] = isBeingSucked ? d.suckColor : ringCol;

    const depthScale = 0.55 + d.depth * 0.60;
    const effBand = isBeingSucked ? Math.max(band, 0.58 + suckFactor * 0.36) : band;
    // Slightly elongate into silky infall dashes & shrink cleanly right inside her open "O" mouth
    const mouthShrink = isBeingSucked ? Math.max(0.32, Math.min(1, Math.hypot(mouthX - x, mouthY - y) / 42)) : 1;
    const len = (0.2 + effBand * 2.25 + suckFactor * 5.8) * d.lenVar * depthScale * mouthShrink;
    const lw = (1.55 + effBand * 1.95) * d.sizeVar * depthScale * mouthShrink;
    const alpha = Math.min(0.95, (0.12 + effBand * 0.82) * (0.58 + d.depth * 0.46) * d.swallowFade * mouthShrink);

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

  // Smoothly open BigFatFish's "O" mouth ONLY when user's cursor brings lit particles near her!
  const directHoverBoost =
    hasPointer && Math.hypot(targetX - mouthX, targetY - mouthY) < Math.max(200, fishW * 0.55) ? 0.65 : 0;
  const targetOpen = fishActive
    ? Math.min(1, (capturedCount > 0 ? 0.45 + activeFeedingScore * 0.14 : 0) + directHoverBoost)
    : 0;
  fishOpenAmount += (targetOpen - fishOpenAmount) * 0.14;
}

onMounted(() => {
  loadFishSprites();
  resize();
  window.addEventListener("resize", resize);
  window.addEventListener("pointermove", onPointerMove, { passive: true });
  window.addEventListener("pointerdown", onPointerDown, { passive: true });
  document.addEventListener("mouseleave", onPointerLeave);
  rafId = requestAnimationFrame(draw);
});

onBeforeUnmount(() => {
  cancelAnimationFrame(rafId);
  window.removeEventListener("resize", resize);
  window.removeEventListener("pointermove", onPointerMove);
  window.removeEventListener("pointerdown", onPointerDown);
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
