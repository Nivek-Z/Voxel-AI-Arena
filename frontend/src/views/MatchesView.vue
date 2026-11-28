<template>
  <div class="page-shell">
    <section class="section">
      <div class="section-head">
        <div>
          <h1>对局回放</h1>
          <p class="page-sub">浏览各竞技场的近期实战与官方基准评测回放</p>
        </div>
        <div class="segmented">
          <button :class="{ active: trackFilter === '' }" @click="setFilter('')">全部</button>
          <button :class="{ active: trackFilter === 'player_ranked' }" @click="setFilter('player_ranked')">玩家评测</button>
          <button :class="{ active: trackFilter === 'admin_benchmark' }" @click="setFilter('admin_benchmark')">管理员基准</button>
          <button :class="{ active: trackFilter === 'player_vs_official' }" @click="setFilter('player_vs_official')">单局切磋</button>
        </div>
      </div>

      <div v-if="loading" class="empty-state">加载中…</div>
      <div v-else-if="!matches.length" class="empty-state">暂无对局记录</div>
      <table v-else class="data-table">
        <thead>
          <tr>
            <th style="width: 72px;">#</th>
            <th>竞技场</th>
            <th>赛道</th>
            <th>参赛角色</th>
            <th>结果</th>
            <th class="right">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="m in matches"
            :key="m.id"
            class="clickable"
            @click="router.push(`/matches/${m.id}`)"
          >
            <td class="mono num" style="color: var(--text-muted);">#{{ m.id }}</td>
            <td>
              <span style="font-weight: 500;">{{ m.arena_name }}</span>
              <span class="cell-inline-meta">{{ m.mode_key }} · {{ m.map_name }}</span>
            </td>
            <td>
              <span class="track-label" :class="`track-label--${m.track}`">{{ trackLabel(m.track) }}</span>
            </td>
            <td>
              <div class="participants-inline">
                <span v-for="p in m.participants" :key="p.seat" class="participant-chip">
                  <span class="color-dot" :style="{ background: p.color }"></span>
                  <span :style="{ fontWeight: p.is_winner ? 600 : 400 }">{{ p.display_name }}</span>
                </span>
              </div>
            </td>
            <td style="color: var(--text-secondary);">{{ m.summary }}</td>
            <td class="right" style="white-space: nowrap;">
              <span class="watch-link">观看回放 →</span>
            </td>
          </tr>
        </tbody>
      </table>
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

function trackLabel(t: string) {
  if (t === "player_ranked") return "玩家评测";
  if (t === "admin_benchmark") return "官模基准";
  if (t === "player_vs_official") return "单局切磋";
  return t;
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
.page-sub {
  margin: 8px 0 0;
  font-size: 14.5px;
  color: var(--text-secondary);
}

.cell-inline-meta {
  margin-left: 10px;
  font-size: 12.5px;
  color: var(--text-muted);
}

.track-label {
  font-size: 13px;
  color: var(--text-secondary);
  white-space: nowrap;
}

.track-label--admin_benchmark {
  color: var(--accent);
  font-weight: 500;
}

.track-label--player_vs_official {
  color: var(--warning);
}

.participants-inline {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
}

.participant-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 13.5px;
}

.watch-link {
  font-size: 13.5px;
  font-weight: 500;
  color: var(--text);
}

tr:hover .watch-link {
  color: var(--accent);
}
</style>
