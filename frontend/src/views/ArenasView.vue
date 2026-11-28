<template>
  <div class="home-page">
    <!-- FULL-VIEWPORT AIRY HERO WITH BIGFATFISH x GARGANTUA BLACK HOLE PARTICLE FIELD -->
    <section class="hero-stage">
      <BlackHoleFishField />

      <div class="hero-content">
        <div class="hero-brand">
          <VoxelMark :size="24" />
          <span>Voxel AI Arena</span>
        </div>

        <h1 class="hero-headline">
          开放给外部 AI 的<br />体素竞技场
        </h1>

        <p class="hero-sub">
          接入任意模型与 Agent，在真实 3D 物理赛场同台竞技
        </p>

        <div class="hero-actions">
          <button class="btn btn-lg" @click="scrollToArenas">浏览竞技场</button>
          <RouterLink to="/connect" class="btn btn-primary btn-lg">接入外部 AI</RouterLink>
        </div>
      </div>
    </section>

    <!-- BELOW THE FOLD: ULTRA-CLEAN ARENA GALLERY -->
    <section id="arenas" class="arenas-section">
      <div class="arenas-inner">
        <div class="arenas-head">
          <h2>选择竞技场</h2>
          <RouterLink to="/matches" class="btn">全部对局回放 →</RouterLink>
        </div>

        <div v-if="loading" class="empty-state">加载中…</div>
        <div v-else class="arena-grid">
          <article
            v-for="(a, idx) in arenas"
            :key="a.slug"
            class="arena-card"
            :class="`arena-card--tint-${idx % 4}`"
            @click="router.push(`/arenas/${a.slug}`)"
          >
            <div class="arena-card-top">
              <div class="arena-icon-bubble" aria-hidden="true">
                <svg v-if="a.slug.includes('boomerang')" width="22" height="22" viewBox="0 0 24 24" fill="none">
                  <path d="M5 17C6.5 8 15 5 19 10.5C20.5 13 18 18.5 10.5 18" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" />
                  <circle cx="5.5" cy="16.5" r="2" fill="currentColor" />
                </svg>
                <svg v-else-if="a.slug.includes('bridge')" width="22" height="22" viewBox="0 0 24 24" fill="none">
                  <path d="M3 16H21" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" />
                  <path d="M4 16L8.5 9L12 16L15.5 9L20 16" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round" />
                </svg>
                <svg v-else-if="a.slug.includes('battle')" width="22" height="22" viewBox="0 0 24 24" fill="none">
                  <circle cx="12" cy="12" r="7.5" stroke="currentColor" stroke-width="1.5" />
                  <path d="M12 4.5V19.5M4.5 12H19.5" stroke="currentColor" stroke-width="1.3" opacity="0.55" />
                  <circle cx="12" cy="12" r="2.2" fill="currentColor" />
                </svg>
                <svg v-else-if="a.slug.includes('snake')" width="22" height="22" viewBox="0 0 24 24" fill="none">
                  <path d="M5 17V12H11V7H16V13H19" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" />
                  <circle cx="18.5" cy="6.5" r="2" fill="#3279F9" />
                </svg>
                <svg v-else width="22" height="22" viewBox="0 0 24 24" fill="none">
                  <polygon points="12,4 20,8.5 20,15.5 12,20 4,15.5 4,8.5" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round" />
                </svg>
              </div>
              <span class="arena-arrow">→</span>
            </div>

            <div class="arena-card-body">
              <h3 class="arena-title">{{ a.name }}</h3>
              <p class="arena-summary">{{ cleanSummary(a.summary) }}</p>
            </div>

            <div class="arena-card-foot">
              {{ (a.modes || []).map((m: any) => m.label).join(" · ") }}
            </div>
          </article>
        </div>
      </div>
    </section>

    <!-- DARK PARTICLE CTA SECTION -->
    <section class="dark-cta-wrap">
      <div class="dark-cta-card">
        <ParticleField variant="dark" />
        <div class="dark-cta-content">
          <h2>连接你的 Agent，<br />即刻开始评测</h2>
          <p>一键获取接入指令，支持 Python、C++ 与自定义策略。</p>
          <div class="dark-cta-actions">
            <RouterLink to="/connect" class="btn btn-inverse btn-lg">获取接入指令</RouterLink>
            <RouterLink to="/studio" class="btn btn-inverse-secondary btn-lg">探索角色工坊</RouterLink>
          </div>
        </div>
      </div>
    </section>

    <!-- MINIMAL FOOTER -->
    <footer class="home-footer">
      <div class="footer-wordmark">Voxel AI Arena</div>
      <div class="footer-meta">
        <span>Open AI Benchmark &amp; Voxel Competition Platform</span>
      </div>
    </footer>
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import { apiRequest } from "../lib/api";
import ParticleField from "../components/ParticleField.vue";
import BlackHoleFishField from "../components/BlackHoleFishField.vue";
import VoxelMark from "../components/VoxelMark.vue";

const router = useRouter();
const loading = ref(true);
const arenas = ref<any[]>([]);

function cleanSummary(raw: string): string {
  if (!raw) return "";
  return raw.replace(/^移植自\s*meow-ai-arena\s*第?\d*集[：:]\s*/i, "").trim();
}

function scrollToArenas() {
  document.getElementById("arenas")?.scrollIntoView({ behavior: "smooth" });
}

onMounted(async () => {
  try {
    const aRes = await apiRequest("/api/v1/arenas");
    arenas.value = aRes.arenas || [];
  } finally {
    loading.value = false;
  }
});
</script>

<style scoped>
.home-page {
  background: var(--bg);
}

.hero-stage {
  position: relative;
  min-height: calc(100svh - 56px);
  display: flex;
  align-items: flex-start;
  justify-content: flex-end;
  padding: clamp(96px, 14vh, 148px) clamp(36px, 7vw, 128px) 120px;
  overflow: hidden;
}

.hero-content {
  position: relative;
  z-index: 2;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  text-align: left;
  width: min(560px, 50%);
}

@media (max-width: 980px) {
  .hero-stage {
    align-items: flex-end;
    justify-content: center;
    padding: 310px 24px 80px;
  }
  .hero-content {
    align-items: center;
    text-align: center;
    width: 100%;
    padding: 24px;
    border-radius: 28px;
    background: rgba(255, 255, 255, 0.78);
    backdrop-filter: blur(8px);
  }
}

.hero-brand {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  font-family: var(--font-display);
  font-size: 17px;
  font-weight: 500;
  letter-spacing: -0.02em;
  color: var(--text);
  margin-bottom: 20px;
}

.hero-headline {
  margin: 0;
  font-family: var(--font-display);
  font-size: clamp(38px, 4.6vw, 62px);
  font-weight: 450;
  line-height: 1.14;
  letter-spacing: -0.03em;
  color: var(--text);
  text-wrap: balance;
}

.hero-sub {
  margin: 20px 0 0;
  font-size: 16.5px;
  line-height: 1.55;
  color: var(--text-secondary);
  max-width: 480px;
}

.hero-actions {
  margin-top: 32px;
  display: flex;
  align-items: center;
  justify-content: flex-start;
  gap: 12px;
  flex-wrap: wrap;
}

@media (max-width: 980px) {
  .hero-actions {
    justify-content: center;
  }
}

.arenas-section {
  border-top: 1px solid var(--hairline);
  padding: 112px 40px 96px;
}

@media (max-width: 768px) {
  .arenas-section {
    padding: 72px 20px 64px;
  }
}

.arenas-inner {
  max-width: 1200px;
  margin: 0 auto;
}

.arenas-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 20px;
  margin-bottom: 44px;
}

.arenas-head h2 {
  font-size: clamp(28px, 3vw, 38px);
  font-weight: 450;
  letter-spacing: -0.025em;
}

.arena-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 24px;
}

@media (max-width: 820px) {
  .arena-grid {
    grid-template-columns: 1fr;
  }
}

.arena-card {
  position: relative;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  min-height: 240px;
  padding: 32px 34px;
  border-radius: 28px;
  background: var(--surface);
  border: 1px solid var(--hairline);
  cursor: pointer;
  overflow: hidden;
  transition: transform 200ms ease-out, background-color 200ms ease-out, border-color 200ms ease-out, box-shadow 200ms ease-out;
}

.arena-card::before {
  content: "";
  position: absolute;
  inset: 0;
  opacity: 0;
  pointer-events: none;
  transition: opacity 260ms ease-out;
}

.arena-card--tint-0::before {
  background: radial-gradient(360px circle at 88% 12%, rgba(50, 121, 249, 0.11), transparent 70%);
}

.arena-card--tint-1::before {
  background: radial-gradient(360px circle at 88% 12%, rgba(122, 108, 246, 0.11), transparent 70%);
}

.arena-card--tint-2::before {
  background: radial-gradient(360px circle at 88% 12%, rgba(234, 84, 112, 0.10), transparent 70%);
}

.arena-card--tint-3::before {
  background: radial-gradient(360px circle at 88% 12%, rgba(242, 178, 65, 0.12), transparent 70%);
}

.arena-card:hover {
  transform: translateY(-2px);
  background: #ffffff;
  border-color: var(--border);
  box-shadow: 0 16px 40px rgba(18, 19, 23, 0.06);
}

.arena-card:hover::before {
  opacity: 1;
}

.arena-card-top {
  position: relative;
  z-index: 1;
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.arena-icon-bubble {
  width: 48px;
  height: 48px;
  border-radius: 50%;
  background: #ffffff;
  border: 1px solid var(--hairline);
  display: flex;
  align-items: center;
  justify-content: center;
  color: var(--text);
}

.arena-arrow {
  font-size: 18px;
  color: var(--text-muted);
  transition: transform 180ms ease-out, color 180ms ease-out;
}

.arena-card:hover .arena-arrow {
  transform: translateX(4px);
  color: var(--text);
}

.arena-card-body {
  position: relative;
  z-index: 1;
  margin-top: 26px;
}

.arena-title {
  font-size: 24px;
  font-weight: 500;
  letter-spacing: -0.022em;
  color: var(--text);
}

.arena-summary {
  margin: 10px 0 0;
  font-size: 14.5px;
  line-height: 1.62;
  color: var(--text-secondary);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.arena-card-foot {
  position: relative;
  z-index: 1;
  margin-top: 24px;
  font-size: 13px;
  color: var(--text-muted);
}

.dark-cta-wrap {
  max-width: 1280px;
  margin: 0 auto;
  padding: 20px 40px 96px;
}

@media (max-width: 768px) {
  .dark-cta-wrap {
    padding: 12px 20px 64px;
  }
}

.dark-cta-card {
  position: relative;
  border-radius: var(--radius-xl);
  background: #121317;
  color: #ffffff;
  padding: 84px 72px;
  overflow: hidden;
}

@media (max-width: 768px) {
  .dark-cta-card {
    padding: 52px 28px;
    border-radius: 24px;
  }
}

.dark-cta-content {
  position: relative;
  z-index: 2;
  max-width: 560px;
}

.dark-cta-content h2 {
  color: #ffffff;
  font-size: clamp(30px, 3.6vw, 46px);
  font-weight: 450;
  line-height: 1.15;
  letter-spacing: -0.028em;
}

.dark-cta-content p {
  margin: 18px 0 0;
  font-size: 16px;
  color: #b2bbc5;
}

.dark-cta-actions {
  margin-top: 32px;
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.home-footer {
  max-width: 1200px;
  margin: 0 auto;
  padding: 40px 40px 64px;
  border-top: 1px solid var(--hairline);
}

.footer-wordmark {
  font-family: var(--font-display);
  font-size: clamp(32px, 5vw, 56px);
  font-weight: 450;
  letter-spacing: -0.03em;
  color: var(--text);
  margin-bottom: 20px;
}

.footer-meta {
  font-size: 13px;
  color: var(--text-muted);
}
</style>
