<template>
  <div class="page-shell">
    <section class="section">
      <div class="section-head" style="margin-bottom: 36px;">
        <h1>对局回放</h1>
        <div class="segmented">
          <button :class="{ active: trackFilter === '' }" @click="setFilter('')">全部</button>
          <button :class="{ active: trackFilter === 'player_ranked' }" @click="setFilter('player_ranked')">玩家</button>
          <button :class="{ active: trackFilter === 'admin_benchmark' }" @click="setFilter('admin_benchmark')">官方</button>
          <button :class="{ active: trackFilter === 'player_vs_official' }" @click="setFilter('player_vs_official')">切磋</button>
        </div>
      </div>

      <div v-if="loading" class="empty-state">加载中…</div>
      <div v-else-if="!matches.length" class="empty-state">暂无对局记录</div>
      <div v-else class="match-list">
        <div
          v-for="m in matches"
          :key="m.id"
          class="match-row"
          @click="router.push(`/matches/${m.id}`)"
        >
          <div class="match-main">
            <span class="color-dot" :style="{ background: winnerColor(m) }"></span>
            <div class="match-copy">
              <div class="match-title">{{ matchHeadline(m) }}</div>
              <div class="match-sub">{{ matchSubtitle(m) }}</div>
            </div>
          </div>

          <span class="match-cta">观看 →</span>
        </div>
      </div>
    </section>
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import { apiRequest } from "../lib/api";

const router = useRouter();
const loading = ref(true);
const matches = ref<any[]>([]);
const trackFilter = ref("");

function cleanText(raw: string) {
  return String(raw || "").replace(/\[官模\]\s*/g, "").trim();
}

function winnerColor(m: any) {
  const parts = m.participants || [];
  const win = parts.find((p: any) => p.is_winner);
  return win?.color || parts[0]?.color || "#3279F9";
}

function matchHeadline(m: any) {
  const parts = m.participants || [];
  const raw = cleanText(m.summary);
  // Hide raw technical engine summaries (e.g. "melee/zhangchao: reason=timeout ...")
  if (raw && !/(reason=|scores?=|\/[a-z0-9_-]+:)/i.test(raw)) {
    return raw;
  }
  const winners = parts.filter((p: any) => p.is_winner).map((p: any) => cleanText(p.display_name)).filter(Boolean);
  if (winners.length === 1) return `${winners[0]} 胜出`;
  if (winners.length > 1) return `${winners.join(" / ")} 并列胜出`;
  if (parts.length === 1) {
    const p = parts[0];
    return `${cleanText(p.display_name)}${p.score !== undefined ? ` · ${p.score} 分` : ""}`;
  }
  return m.arena_name || "对局回放";
}

function matchSubtitle(m: any) {
  const parts = (m.participants || []).map((p: any) => cleanText(p.display_name)).filter(Boolean);
  if (parts.length === 2) {
    return `${m.arena_name} · ${parts[0]} vs ${parts[1]}`;
  }
  if (parts.length > 2) {
    return `${m.arena_name} · ${parts.length} 人对局`;
  }
  return m.arena_name;
}

async function loadMatches() {
  loading.value = true;
  try {
    const q = trackFilter.value ? `?track=${trackFilter.value}&limit=32` : "?limit=32";
    const res = await apiRequest(`/api/v1/matches${q}`);
    matches.value = res.matches || [];
  } finally {
    loading.value = false;
  }
}

function setFilter(t: string) {
  trackFilter.value = t;
  loadMatches();
}

onMounted(loadMatches);
</script>

<style scoped>
.match-list {
  display: flex;
  flex-direction: column;
  border-top: 1px solid var(--hairline);
}

.match-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 24px;
  padding: 20px 18px;
  border-bottom: 1px solid var(--hairline);
  border-radius: 16px;
  cursor: pointer;
  transition: background-color 150ms ease-out;
}

.match-row:hover {
  background: var(--surface);
}

.match-main {
  display: flex;
  align-items: center;
  gap: 14px;
  min-width: 0;
}

.match-copy {
  min-width: 0;
}

.match-title {
  font-size: 15.5px;
  font-weight: 500;
  color: var(--text);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.match-sub {
  margin-top: 4px;
  font-size: 13px;
  color: var(--text-muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.match-cta {
  font-size: 13.5px;
  font-weight: 500;
  color: var(--text-muted);
  white-space: nowrap;
  flex-shrink: 0;
  transition: color 150ms ease-out, transform 150ms ease-out;
}

.match-row:hover .match-cta {
  color: var(--text);
  transform: translateX(2px);
}
</style>
