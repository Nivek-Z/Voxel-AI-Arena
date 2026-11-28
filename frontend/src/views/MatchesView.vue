<template>
  <div class="page-shell">
    <section class="section">
      <div class="section-head" style="margin-bottom: 32px;">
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
          <div class="match-left">
            <div class="match-headline">{{ cleanName(m.summary) || m.arena_name }}</div>
            <div class="match-sub">
              <span>{{ m.arena_name }}</span>
              <span v-if="!trackFilter">· {{ trackLabel(m.track) }}</span>
            </div>
          </div>

          <div class="match-players">
            <span v-for="(p, idx) in (m.participants || []).slice(0, 4)" :key="p.seat" class="player-item">
              <span v-if="idx > 0" class="vs-sep">·</span>
              <span class="color-dot" :style="{ background: p.color }"></span>
              <span :class="{ 'is-winner': p.is_winner }">{{ cleanName(p.display_name) }}</span>
            </span>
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

function cleanName(name: string) {
  return String(name || "").replace(/^\[官模\]\s*/, "");
}

function trackLabel(t: string) {
  if (t === "player_ranked") return "玩家评测";
  if (t === "admin_benchmark") return "官模基准";
  if (t === "player_vs_official") return "单局切磋";
  return "";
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
  display: grid;
  grid-template-columns: minmax(220px, 1fr) minmax(0, 1.4fr) auto;
  align-items: center;
  gap: 24px;
  padding: 20px 16px;
  border-bottom: 1px solid var(--hairline);
  border-radius: 14px;
  cursor: pointer;
  transition: background-color 150ms ease-out;
}

.match-row:hover {
  background: var(--surface);
}

@media (max-width: 820px) {
  .match-row {
    grid-template-columns: 1fr auto;
    gap: 10px 16px;
  }
  .match-players {
    grid-column: 1 / -1;
  }
}

.match-left {
  min-width: 0;
}

.match-headline {
  font-size: 15.5px;
  font-weight: 500;
  color: var(--text);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.match-sub {
  margin-top: 4px;
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  color: var(--text-muted);
}

.match-players {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 8px;
  font-size: 13.5px;
  color: var(--text-secondary);
}

.player-item {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  white-space: nowrap;
}

.player-item .is-winner {
  color: var(--text);
  font-weight: 500;
}

.vs-sep {
  color: var(--text-muted);
  opacity: 0.5;
  margin-right: 2px;
}

.match-cta {
  font-size: 13.5px;
  font-weight: 500;
  color: var(--text-muted);
  white-space: nowrap;
  transition: color 150ms ease-out, transform 150ms ease-out;
}

.match-row:hover .match-cta {
  color: var(--text);
  transform: translateX(2px);
}
</style>
