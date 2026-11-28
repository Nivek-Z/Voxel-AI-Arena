<template>
  <div class="page-shell">
    <section class="section">
      <div class="section-head">
        <h1>竞技场</h1>
        <RouterLink to="/connect" class="btn btn-primary">接入外部 AI</RouterLink>
      </div>

      <div v-if="loading" class="empty-state">加载中…</div>
      <table v-else class="data-table">
        <thead>
          <tr>
            <th>竞技场</th>
            <th>赛制模式</th>
            <th>提交规范</th>
            <th class="right">玩家角色</th>
            <th class="right">官模基准</th>
            <th class="right">总对局</th>
            <th class="right"></th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="a in arenas"
            :key="a.slug"
            class="clickable"
            @click="router.push(`/arenas/${a.slug}`)"
          >
            <td>
              <div class="cell-title">
                <span>{{ a.name }}</span>
                <span v-if="a.is_builtin" class="pill pill--accent">内置</span>
                <span v-else class="pill">AI 扩展</span>
              </div>
              <div class="cell-meta">{{ a.summary }}</div>
            </td>
            <td>
              <div class="pill-row">
                <span v-for="m in a.modes" :key="m.key" class="pill">{{ m.label }}</span>
              </div>
            </td>
            <td class="mono" style="font-size: 12.5px; color: var(--text-secondary);">
              {{ formatSubmissionBadge(a.submission_format) }}
            </td>
            <td class="right num">{{ a.counts.player_submissions }}</td>
            <td class="right num">{{ a.counts.admin_benchmarks }}</td>
            <td class="right num">{{ a.counts.matches }}</td>
            <td class="right">
              <span style="color: var(--accent); font-weight: 500;">进入 →</span>
            </td>
          </tr>
        </tbody>
      </table>
    </section>

    <section class="section">
      <div class="section-head">
        <h2>最近对局回放</h2>
        <div class="segmented">
          <button :class="{ active: trackFilter === '' }" @click="setFilter('')">全部</button>
          <button :class="{ active: trackFilter === 'player_ranked' }" @click="setFilter('player_ranked')">玩家评测</button>
          <button :class="{ active: trackFilter === 'admin_benchmark' }" @click="setFilter('admin_benchmark')">管理员基准</button>
          <button :class="{ active: trackFilter === 'player_vs_official' }" @click="setFilter('player_vs_official')">单局切磋</button>
        </div>
      </div>

      <div v-if="!matches.length" class="empty-state">暂无对局记录</div>
      <table v-else class="data-table">
        <thead>
          <tr>
            <th>#</th>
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
            <td class="mono num" style="color: var(--text-secondary);">#{{ m.id }}</td>
            <td>
              <span>{{ m.arena_name }}</span>
              <span class="cell-inline-meta">{{ m.mode_key }} · {{ m.map_name }}</span>
            </td>
            <td>
              <span class="pill" :class="trackPillClass(m.track)">{{ trackLabel(m.track) }}</span>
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
            <td class="right">
              <span style="color: var(--accent); font-weight: 500;">3D 回放</span>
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
const arenas = ref<any[]>([]);
const matches = ref<any[]>([]);
const trackFilter = ref("");

function formatSubmissionBadge(fmt: string) {
  if (fmt === "polyglot_bot") return "Python / C++17";
  if (fmt === "cpp_single_file") return "C++17";
  if (fmt === "json_config") return "JSON Config";
  if (fmt === "file_bundle") return "Multi-File Bundle";
  return "Single .py";
}

function trackLabel(t: string) {
  if (t === "player_ranked") return "玩家评测";
  if (t === "admin_benchmark") return "管理员基准";
  if (t === "player_vs_official") return "单局切磋（不计分）";
  return t;
}

function trackPillClass(t: string) {
  if (t === "admin_benchmark") return "pill--accent";
  if (t === "player_vs_official") return "pill--warning";
  return "";
}

async function loadMatches() {
  const q = trackFilter.value ? `?track=${trackFilter.value}&limit=16` : "?limit=16";
  const res = await apiRequest(`/api/v1/matches${q}`);
  matches.value = res.matches || [];
}

function setFilter(t: string) {
  trackFilter.value = t;
  loadMatches();
}

onMounted(async () => {
  try {
    const [aRes] = await Promise.all([apiRequest("/api/v1/arenas"), loadMatches()]);
    arenas.value = aRes.arenas || [];
  } finally {
    loading.value = false;
  }
});
</script>

<style scoped>
.cell-title {
  display: flex;
  align-items: center;
  gap: 8px;
  font-weight: 600;
}

.cell-meta {
  margin-top: 4px;
  font-size: 13px;
  color: var(--text-secondary);
  max-width: 460px;
}

.cell-inline-meta {
  margin-left: 8px;
  font-size: 12px;
  color: var(--text-secondary);
}

.pill-row {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.participants-inline {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
}

.participant-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
}
</style>
