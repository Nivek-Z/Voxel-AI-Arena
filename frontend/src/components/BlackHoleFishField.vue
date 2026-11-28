<template>
  <canvas ref="canvasRef" class="blackhole-canvas" aria-hidden="true"></canvas>
</template>

<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from "vue";

interface InfallParticle {
  // Polar-elliptical spiral coordinates relative to the black hole singularity (mouth/horizon)
  radius: number;    // 0.04 (event horizon) .. 1.0+ (outer rim)
  angle: number;     // radians around the flattened accretion ellipse
  radialSpeed: number;
  angularSpeed: number;
  laneSpread: number;
  size: number;
  baseLen: number;
  r: number;
  g: number;
  b: number;
  alpha: number;
  phase: number;
  depth: number;
}

interface ArchParticle {
  tPos: number;      // 0..1 progress curving up & over her crown
  speed: number;
  radSpread: number;
  size: number;
  len: number;
  r: number;
  g: number;
  b: number;
  alpha: number;
  phase: number;
}

interface RimDust {
  ang: number;
  distNorm: number;
  phase: number;
  size: number;
  r: number;
  g: number;
  b: number;
}

interface ShipTrailDot {
  x: number;
  y: number;
  life: number;
  vy: number;
}

const canvasRef = ref<HTMLCanvasElement | null>(null);
let ctx: CanvasRenderingContext2D | null = null;
let rafId = 0;
let width = 0;
let height = 0;
let dpr = 1;

// Softly feathered BigFatFish sprites (closed mouth & wide-open "O" black-hole suction mouth)
let imgClosed: HTMLImageElement | null = null;
let imgOpen: HTMLImageElement | null = null;
let closedReady = false;
let openReady = false;

let infallParticles: InfallParticle[] = [];
let archParticles: ArchParticle[] = [];
let rimDust: RimDust[] = [];
let shipTrail: ShipTrailDot[] = [];

// Live cursor interaction
let ptrX = -9999;
let ptrY = -9999;
let smoothPtrX = -9999;
let smoothPtrY = -9999;
let ptrActive = false;

function makeRng(seed: number) {
  let s = seed >>> 0;
  return () => {
    s = (s * 1664525 + 1013904223) >>> 0;
    return s / 4294967296;
  };
}

function respawnInfall(p: InfallParticle, rand: () => number, initial = false) {
  // Spawn across wide right & lower accretion expanse so particles visibly converge toward her!
  p.radius = initial ? 0.08 + Math.pow(rand(), 0.72) * 1.12 : 0.88 + rand() * 0.34;
  // Bias angles toward the wide lower-right accretion sweep (-0.42 rad .. +3.25 rad)
  p.angle = -0.52 + rand() * (Math.PI + 0.85);
}

function initSimulation() {
  const rand = makeRng(20261128);

  // Palette: molten Gargantua gold + amber + coral rose + cosmic cobalt/violet (pure & crisp on #FFFFFF)
  const infallPalette: [number, number, number][] = [
    [245, 158, 11], // Luminous Amber Gold
    [234, 88, 12],  // Solar Tangerine
    [217, 119, 6],  // Burnished Gold
    [251, 191, 36], // Bright Photon Gold
    [232, 84, 118], // Spectral Coral Rose
    [118, 92, 246], // Cosmic Violet
    [43, 108, 246], // Antigravity Cobalt Blue
  ];

  infallParticles = [];
  for (let i = 0; i < 720; i++) {
    const depth = 0.4 + Math.pow(rand(), 0.75) * 0.6;
    // Inner warm gold dominant; outer streams carry subtle cobalt/violet Antigravity tint
    const isOuterTint = rand() > 0.74;
    const col = isOuterTint
      ? infallPalette[4 + Math.floor(rand() * 3)]
      : infallPalette[Math.floor(rand() * 4)];
    const p: InfallParticle = {
      radius: 0.5,
      angle: 0,
      radialSpeed: 0.095 + rand() * 0.105,
      angularSpeed: 0.18 + rand() * 0.24,
      laneSpread: (rand() - 0.5) * 0.22,
      size: (1.35 + depth * 1.45) * (0.85 + rand() * 0.35),
      baseLen: 2.2 + depth * 4.4 + rand() * 2.2,
      r: col[0],
      g: col[1],
      b: col[2],
      alpha: 0.28 + depth * 0.62,
      phase: rand() * Math.PI * 2,
      depth,
    };
    respawnInfall(p, rand, true);
    infallParticles.push(p);
  }

  // Gargantua gravitational lensing arch particles streaming tightly UP & OVER her crown
  const archPalette: [number, number, number][] = [
    [245, 158, 11],
    [234, 88, 12],
    [217, 119, 6],
    [251, 191, 36],
    [244, 114, 182],
    [59, 130, 246],
  ];
  archParticles = [];
  for (let i = 0; i < 380; i++) {
    const shell = Math.pow(rand(), 1.35);
    const col = shell < 0.84 ? archPalette[Math.floor(rand() * 4)] : archPalette[4 + Math.floor(rand() * 2)];
    archParticles.push({
      tPos: rand(),
      speed: 0.075 + (1 - shell) * 0.11 + rand() * 0.035,
      radSpread: 0.94 + shell * 0.36 + (rand() - 0.5) * 0.07,
      size: (1.3 + (1 - shell) * 1.4) * (0.85 + rand() * 0.35),
      len: 2.2 + (1 - shell) * 4.8 + rand() * 2.2,
      r: col[0],
      g: col[1],
      b: col[2],
      alpha: 0.30 + (1 - shell) * 0.62,
      phase: rand() * Math.PI * 2,
    });
  }

  // Delicate particle-dissolve halo hugging her feathered blue hair & crown so sprite melts into particles
  rimDust = [];
  for (let i = 0; i < 120; i++) {
    const isBlue = rand() < 0.62;
    rimDust.push({
      ang: -Math.PI * 1.02 + rand() * (Math.PI * 1.06),
      distNorm: 0.78 + rand() * 0.24,
      phase: rand() * Math.PI * 2,
      size: 1.1 + rand() * 1.5,
      r: isBlue ? 78 : 245,
      g: isBlue ? 124 : 168,
      b: isBlue ? 212 : 46,
    });
  }

  shipTrail = [];
}

function loadSprites() {
  imgClosed = new Image();
  imgClosed.onload = () => {
    closedReady = true;
  };
  imgClosed.src = "/fish-closed.png";

  imgOpen = new Image();
  imgOpen.onload = () => {
    openReady = true;
  };
  imgOpen.src = "/fish-open.png";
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
  if (e.clientY < rect.top - 60 || e.clientY > rect.bottom + 60) {
    ptrActive = false;
    return;
  }
  ptrX = e.clientX - rect.left;
  ptrY = e.clientY - rect.top;
  if (!ptrActive) {
    smoothPtrX = ptrX;
    smoothPtrY = ptrY;
  }
  ptrActive = true;
}

function onPointerLeave() {
  ptrActive = false;
}

let lastTime = 0;
const respawnRand = makeRng(9911);

function draw(now: number) {
  rafId = requestAnimationFrame(draw);
  if (!ctx || width <= 1 || height <= 1) return;

  const dt = lastTime ? Math.min(0.05, (now - lastTime) / 1000) : 0.016;
  lastTime = now;
  const t = now * 0.001;

  if (ptrActive) {
    smoothPtrX += (ptrX - smoothPtrX) * 0.14;
    smoothPtrY += (ptrY - smoothPtrY) * 0.14;
  }

  ctx.clearRect(0, 0, width, height);

  // Responsive black-hole + BigFatFish framing
  const isCompact = width < 980;
  const headW = isCompact ? Math.min(width * 0.74, 340) : Math.min(width * 0.34, height * 0.58, 440);
  const headH = headW * (174 / 256);

  // Living GIF-faithful suction rhythm (inhale -> wide open "O" mouth suction -> calm exhale)
  // Plus extra suction boost when cursor hovers near her!
  const rawWave = 0.5 + 0.5 * Math.sin(t * 1.48 - 0.4) + 0.18 * Math.sin(t * 2.96 - 1.2);
  let suction = Math.max(0, Math.min(1, (rawWave - 0.14) / 0.86));
  // Smooth S-curve so open-mouth hold feels expressive & adorable
  suction = suction * suction * (3 - 2 * suction);

  const headBaseX = isCompact ? (width - headW) * 0.5 : Math.max(28, width * 0.055);
  const headBaseY = isCompact ? Math.max(20, height * 0.04) : Math.max(46, height * 0.16);

  // Black-hole mouth singularity coordinates (exact mouth center of fish-open.png: nx≈0.43, ny≈0.88)
  const sinkX = headBaseX + headW * 0.43;
  const sinkY = headBaseY + headH * 0.89;

  if (ptrActive) {
    const cursorDistToFish = Math.hypot(smoothPtrX - sinkX, smoothPtrY - sinkY);
    if (cursorDistToFish < headW * 0.95) {
      const hoverBoost = 1 - cursorDistToFish / (headW * 0.95);
      suction = Math.min(1, suction + hoverBoost * 0.55);
    }
  }

  // Head subtly rises and swells as she opens her mouth to inhale!
  const inhaleLift = -suction * 7.5 + Math.sin(t * 0.9) * 2.0;
  const inhaleScale = 1 + suction * 0.026;
  const drawW = headW * inhaleScale;
  const drawH = headH * inhaleScale;
  const drawX = headBaseX - (drawW - headW) * 0.5;
  const drawY = headBaseY + inhaleLift - (drawH - headH) * 0.5;
  const archCx = headBaseX + headW * 0.45;
  const horizonY = headBaseY + headH * 0.93;

  // 1. Soft incandescent Gargantua aura behind her head & mouth singularity
  const auraR = headW * (0.76 + suction * 0.08);
  const auraGrad = ctx.createRadialGradient(archCx, horizonY - headH * 0.34, headW * 0.24, archCx, horizonY - headH * 0.34, auraR);
  auraGrad.addColorStop(0, "rgba(254, 243, 199, 0.0)");
  auraGrad.addColorStop(0.56, `rgba(245, 158, 11, ${(0.075 + suction * 0.055).toFixed(3)})`);
  auraGrad.addColorStop(0.80, `rgba(234, 88, 12, ${(0.035 + suction * 0.025).toFixed(3)})`);
  auraGrad.addColorStop(1, "rgba(255, 255, 255, 0)");
  ctx.fillStyle = auraGrad;
  ctx.beginPath();
  ctx.arc(archCx, horizonY - headH * 0.34, auraR, 0, Math.PI * 2);
  ctx.fill();

  // 2. Gargantua Gravitational Lensing Arch (curving tightly UP and OVER her crown)
  // Arch contracts slightly and speeds up during inhale peak!
  const archRx = headW * (0.535 - suction * 0.018);
  const archRy = headH * (0.98 - suction * 0.02);
  const archSpeedMul = 1 + suction * 0.95;

  for (let i = 0; i < archParticles.length; i++) {
    const p = archParticles[i];
    p.tPos = (p.tPos + p.speed * archSpeedMul * dt) % 1;

    const ang = 0.08 - p.tPos * (Math.PI + 0.16);
    const wave = Math.sin(ang * 3 + t * 1.4 + p.phase) * 0.026;
    const rScale = p.radSpread + wave;

    let x = archCx + Math.cos(ang) * archRx * rScale;
    let y = horizonY + Math.sin(ang) * archRy * rScale;

    const edgeFade = Math.sin(p.tPos * Math.PI);
    if (edgeFade < 0.04) continue;

    let tangAng = ang - Math.PI * 0.5;
    if (ptrActive) {
      const dx = x - smoothPtrX;
      const dy = y - smoothPtrY;
      const dist = Math.hypot(dx, dy) || 1;
      if (dist < 140) {
        const f = Math.pow(1 - dist / 140, 2);
        x += (dx / dist) * f * 20;
        y += (dy / dist) * f * 20;
        tangAng += f * 0.25;
      }
    }

    const shimmer = 0.78 + 0.22 * Math.sin(t * 2.5 + p.phase);
    const alpha = Math.min(0.94, p.alpha * edgeFade * shimmer * (0.85 + suction * 0.25));
    const stretchLen = p.len * (1 + suction * 0.35);
    const hx = Math.cos(tangAng) * stretchLen * 0.5;
    const hy = Math.sin(tangAng) * stretchLen * 0.5;

    ctx.strokeStyle = `rgba(${p.r}, ${p.g}, ${p.b}, ${alpha.toFixed(3)})`;
    ctx.lineWidth = p.size;
    ctx.lineCap = "round";
    ctx.beginPath();
    ctx.moveTo(x - hx, y - hy);
    ctx.lineTo(x + hx, y + hy);
    ctx.stroke();
  }

  // 3. Softly Feathered Animated BigFatFish Sprite (smooth crossfade: closed -> wide-open "O" suction mouth!)
  if (closedReady && imgClosed) {
    ctx.save();
    ctx.globalAlpha = 1.0;
    ctx.drawImage(imgClosed, drawX, drawY, drawW, drawH);
    if (openReady && imgOpen && suction > 0.01) {
      ctx.globalAlpha = suction;
      ctx.drawImage(imgOpen, drawX, drawY, drawW, drawH);
    }
    ctx.restore();
  }

  // 4. Delicate Rim-Dissolve Particles along her hair/frills (blends sprite seamlessly into particles!)
  for (let i = 0; i < rimDust.length; i++) {
    const rd = rimDust[i];
    const drift = Math.sin(t * 1.4 + rd.phase) * 4.5;
    const rx = archCx + Math.cos(rd.ang) * (drawW * 0.49 * rd.distNorm) + drift * 0.5;
    const ry = horizonY + Math.sin(rd.ang) * (drawH * 0.90 * rd.distNorm) + drift * 0.4;
    if (ry > horizonY - 4) continue;
    const a = 0.22 + 0.34 * (0.5 + 0.5 * Math.sin(t * 2.1 + rd.phase));
    ctx.fillStyle = `rgba(${rd.r}, ${rd.g}, ${rd.b}, ${a.toFixed(3)})`;
    ctx.beginPath();
    ctx.arc(rx, ry, rd.size, 0, Math.PI * 2);
    ctx.fill();
  }

  // 5. TRUE BLACK HOLE INWARD-GATHERING ACCRETION PARTICLES (ALL SPIRALING TOWARD HER MOUTH!)
  const ellipseRx = Math.max(width * 0.86, 680);
  const ellipseRy = Math.max(height * 0.46, 260);
  const suctionPull = 1 + suction * 1.55; // Surges strongly whenever she opens her "O" mouth!

  for (let i = 0; i < infallParticles.length; i++) {
    const p = infallParticles[i];

    // Gravitational acceleration increases sharply as radius -> 0 (Keplerian 1/r infall!)
    const gravBoost = 0.55 + 0.65 / Math.max(0.14, p.radius);
    const prevR = p.radius;
    const prevAng = p.angle;

    p.radius -= p.radialSpeed * gravBoost * suctionPull * dt;
    // Swirl inward clockwise/counterclockwise along the flattened accretion plane
    p.angle += p.angularSpeed * (0.5 + 0.45 / Math.max(0.18, p.radius)) * dt;

    if (p.radius < 0.035) {
      respawnInfall(p, respawnRand, false);
      continue;
    }

    // Perspective projection: wide horizontal disk centered on her mouth/event horizon
    const mapPos = (rad: number, ang: number) => {
      const cosA = Math.cos(ang);
      const sinA = Math.sin(ang);
      // Flatten upper half strongly so particles converge along the horizontal disk & sweep cleanly below text
      const yScale = sinA < 0 ? 0.24 : 0.95;
      const x = sinkX + cosA * ellipseRx * rad;
      const y = sinkY + sinA * ellipseRy * rad * yScale + p.laneSpread * 90 * rad;
      return [x, y] as const;
    };

    const [px0, py0] = mapPos(prevR, prevAng);
    let [x, y] = mapPos(p.radius, p.angle);

    // Keep clean readability over the upper-right hero typography area (soft fade if particle drifts behind title)
    let textFade = 1.0;
    if (!isCompact && x > width * 0.46 && y < height * 0.56) {
      textFade = 0.24;
    }

    // Velocity vector pointing INWARD along actual spiral infall direction!
    let dir = Math.atan2(y - py0, x - px0);

    // Cursor gravity interaction
    if (ptrActive) {
      const dx = x - smoothPtrX;
      const dy = y - smoothPtrY;
      const dist = Math.hypot(dx, dy) || 1;
      if (dist < 160) {
        const f = Math.pow(1 - dist / 160, 2);
        x += (dx / dist) * f * 24;
        y += (dy / dist) * f * 20;
      }
    }

    if (x < -30 || x > width + 30 || y < -20 || y > height + 20) continue;

    // Smooth fade-in at outer spawn rim & incandescent glow right as particle plunges into her mouth!
    const outerFade = Math.min(1, Math.max(0, (1.18 - p.radius) / 0.28));
    const innerFade = Math.min(1, Math.max(0, (p.radius - 0.035) / 0.07));
    const horizonHeat = Math.max(0, 1 - p.radius * 2.2);
    const shimmer = 0.80 + 0.20 * Math.sin(t * 2.3 + p.phase);

    const alpha = Math.min(0.95, p.alpha * outerFade * innerFade * shimmer * textFade * (0.85 + suction * 0.25));
    if (alpha < 0.03) continue;

    // Particles elongate into bright luminous infall streaks as they accelerate into the black hole!
    const len = p.baseLen * (0.75 + horizonHeat * 1.45 + suction * 0.45);
    const lw = p.size * (0.85 + horizonHeat * 0.35);

    // Shift hotter toward bright golden-amber near the event horizon
    const rCol = Math.round(p.r + (248 - p.r) * horizonHeat * 0.75);
    const gCol = Math.round(p.g + (176 - p.g) * horizonHeat * 0.65);
    const bCol = Math.round(p.b + (38 - p.b) * horizonHeat * 0.65);

    const hx = Math.cos(dir) * len * 0.5;
    const hy = Math.sin(dir) * len * 0.5;

    ctx.strokeStyle = `rgba(${rCol}, ${gCol}, ${bCol}, ${alpha.toFixed(3)})`;
    ctx.lineWidth = lw;
    ctx.lineCap = "round";
    ctx.beginPath();
    ctx.moveTo(x - hx, y - hy);
    ctx.lineTo(x + hx, y + hy);
    ctx.stroke();
  }

  // 6. Soft golden glow pulse right in front of her inhaling "O" mouth
  if (suction > 0.08) {
    const mGrad = ctx.createRadialGradient(sinkX, sinkY + 4, 2, sinkX, sinkY + 4, headW * 0.22);
    mGrad.addColorStop(0, `rgba(251, 191, 36, ${(suction * 0.26).toFixed(3)})`);
    mGrad.addColorStop(0.55, `rgba(245, 158, 11, ${(suction * 0.11).toFixed(3)})`);
    mGrad.addColorStop(1, "rgba(255, 255, 255, 0)");
    ctx.fillStyle = mGrad;
    ctx.beginPath();
    ctx.arc(sinkX, sinkY + 4, headW * 0.22, 0, Math.PI * 2);
    ctx.fill();
  }

  // 7. Tiny Easter-Egg Spaceship skimming bravely past her chin as particles rush inward!
  const shipCycle = (t * 0.078) % 1;
  const sx = headBaseX - 18 + shipCycle * (width * 0.48);
  const sy = horizonY + 52 - Math.sin(shipCycle * Math.PI) * 18 - suction * 6 + Math.sin(t * 2.4) * 2;
  const shipAlpha = Math.min(1, shipCycle * 6, (1 - shipCycle) * 5);

  if (shipAlpha > 0.05) {
    shipTrail.push({ x: sx - 8, y: sy + 2, life: 1.0, vy: (Math.random() - 0.5) * 6 });
    if (shipTrail.length > 28) shipTrail.shift();

    for (let i = shipTrail.length - 1; i >= 0; i--) {
      const tr = shipTrail[i];
      tr.x -= (48 + suction * 20) * dt;
      tr.y += (6 + tr.vy) * dt;
      tr.life -= dt * 1.65;
      if (tr.life <= 0) {
        shipTrail.splice(i, 1);
        continue;
      }
      ctx.strokeStyle = `rgba(79, 70, 229, ${(tr.life * 0.7 * shipAlpha).toFixed(3)})`;
      ctx.lineWidth = 1.6 * tr.life + 0.6;
      ctx.lineCap = "round";
      ctx.beginPath();
      ctx.moveTo(tr.x, tr.y);
      ctx.lineTo(tr.x - 7, tr.y + 1.5);
      ctx.stroke();
    }

    ctx.save();
    ctx.translate(sx, sy);
    ctx.rotate(-0.18 - suction * 0.06);
    ctx.fillStyle = `rgba(18, 19, 23, ${(0.88 * shipAlpha).toFixed(3)})`;
    ctx.beginPath();
    ctx.moveTo(9, 0);
    ctx.lineTo(-6, -3.5);
    ctx.lineTo(-3.5, 0);
    ctx.lineTo(-6, 3.5);
    ctx.closePath();
    ctx.fill();
    ctx.restore();
  }
}

onMounted(() => {
  initSimulation();
  loadSprites();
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
.blackhole-canvas {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  pointer-events: none;
  display: block;
}
</style>
