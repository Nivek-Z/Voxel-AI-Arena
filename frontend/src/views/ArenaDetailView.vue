<template>
  <div class="page-shell">
    <div v-if="!arena" class="empty-state">加载中…</div>
    <template v-else>
      <div class="section-head">
        <div>
          <RouterLink to="/" class="back-link">← 竞技场</RouterLink>
          <h1 style="margin-top: 10px;">{{ arena.name }}</h1>
        </div>

        <div class="segmented">
          <button :class="{ active: track === 'player' }" @click="switchTrack('player')">玩家榜</button>
          <button :class="{ active: track === 'admin' }" @click="switchTrack('admin')">管理员榜</button>
        </div>
      </div>

      <div class="tabs" style="margin-top: 28px;">
        <button :class="{ active: mainTab === 'leaderboard' }" @click="mainTab = 'leaderboard'">排行榜</button>
        <button :class="{ active: mainTab === 'matches' }" @click="mainTab = 'matches'; loadFilteredMatches()">对局回放</button>
        <button :class="{ active: mainTab === 'brief' }" @click="loadBrief(); mainTab = 'brief'">规则与接入</button>
      </div>

      <!-- TAB 1: Clean Minimal Leaderboard -->
      <div v-if="mainTab === 'leaderboard'" class="section" style="margin-top: 32px;">
        <div v-if="actionError" class="banner banner--error">{{ actionError }}</div>
        <div v-if="actionNotice" class="banner banner--success">{{ actionNotice }}</div>

        <!-- Clean Evaluation Action Strip (only shows controls relevant to current user) -->
        <div v-if="authState.user" class="action-strip">
          <template v-if="mySubmittedChars.length">
            <select v-model="selectedCharSlug" class="select" style="width: 200px;" @change="loadEvalPlan">
              <option v-for="c in mySubmittedChars" :key="c.slug" :value="c.slug">
                {{ c.name }}
              </option>
            </select>

            <button
              class="btn btn-primary"
              :disabled="!selectedCharSlug || evalStarting || isEvalRunning"
              @click="startPlayerEval"
            >
              {{ isEvalRunning ? "评测中…" : evalStarting ? "启动中…" : "开始评测" }}
            </button>

            <button
              v-if="!isSoloArena && benchmarks.length"
              class="btn"
              @click="showPracticeBar = !showPracticeBar"
            >
              单局切磋
            </button>
          </template>

          <RouterLink v-else to="/studio" class="btn">
            去角色工坊提交 Bot →
          </RouterLink>
        </div>

        <!-- Expandable Optional Practice Bar -->
        <div v-if="showPracticeBar && !isSoloArena && benchmarks.length && mySubmittedChars.length" class="practice-drawer">
          <select v-model="practiceMode" class="select" style="width: 140px;">
            <option v-for="m in arena.modes" :key="m.key" :value="m.key">{{ m.label }}</option>
          </select>
          <select v-model="selectedBenchmarkId" class="select" style="width: 220px;">
            <option v-for="b in benchmarks" :key="b.id" :value="b.id">{{ b.label }}</option>
          </select>
          <button
            class="btn btn-primary btn-sm"
            :disabled="!selectedCharSlug || !selectedBenchmarkId || practiceBusy"
            @click="triggerChallengeOfficial"
          >
            {{ practiceBusy ? "运行中…" : "开始切磋" }}
          </button>
        </div>

        <!-- Live Async Evaluation Progress -->
        <div v-if="activeEvalRun" class="eval-progress-panel">
          <div class="eval-progress-head">
            <div style="display: flex; align-items: center; gap: 12px;">
              <span style="font-weight: 500;">{{ activeEvalRun.character_name }}</span>
              <span class="mono num" style="font-size: 13px; color: var(--text-muted);">
                {{ activeEvalRun.completed_matches }} / {{ activeEvalRun.total_matches }} 局 ({{ activeEvalRun.progress_pct }}%)
              </span>
            </div>
            <button
              v-if="activeEvalRun.status === 'pending' || activeEvalRun.status === 'running'"
              class="btn btn-sm btn-danger"
              @click="cancelPlayerEval"
            >
              取消
            </button>
            <button v-else class="btn btn-ghost btn-sm" @click="activeEvalRun = null">关闭</button>
          </div>
          <div class="progress-track">
            <div
              class="progress-fill"
              :class="{ 'progress-fill--done': activeEvalRun.status === 'completed', 'progress-fill--err': activeEvalRun.status === 'failed' }"
              :style="{ width: `${activeEvalRun.progress_pct}%` }"
            ></div>
          </div>
        </div>

        <!-- Mode Switcher + Optional Search (only shown when board has > 6 entries) -->
        <div class="mode-bar">
          <div v-if="(leaderboard.available_modes || []).length > 1" class="segmented">
            <button
              v-for="m in leaderboard.available_modes || []"
              :key="m.key"
              :class="{ active: modeKey === m.key }"
              @click="switchMode(m.key)"
            >
              {{ m.label }}
            </button>
          </div>

          <input
            v-if="(leaderboard.entries || []).length > 6"
            v-model="lbSearch"
            class="input"
            style="width: 220px; margin-left: auto;"
            placeholder="搜索选手…"
          />
        </div>

        <!-- Clean Minimalist Leaderboard List -->
        <div v-if="filteredLeaderboardRows.length" class="lb-list" :class="{ 'lb-list--compact': track === 'admin' && !lbSchema.show_win_rate }">
          <div class="lb-head">
            <span class="col-rank">名次</span>
            <span class="col-entity">{{ track === "admin" ? "官方模型" : "玩家角色" }}</span>
            <span class="col-score right">{{ lbSchema.primary_label || "分数" }}</span>
            <span v-if="track === 'player'" class="col-extra right">官模排位</span>
            <span v-else-if="lbSchema.show_win_rate" class="col-extra right">胜率</span>
            <span class="col-action right"></span>
          </div>

          <div
            v-for="row in filteredLeaderboardRows"
            :key="row.row_key || `${row.entity_type}-${row.entity_id}`"
            class="lb-row"
            :class="{ clickable: track === 'player' && row.matches > 0 }"
            @click="track === 'player' && row.matches > 0 && openShadowModal(row)"
          >
            <div class="col-rank mono num">
              {{ row.matches > 0 ? row.rank : "—" }}
            </div>

            <div class="col-entity">
              <PlayerAvatar v-if="track === 'player'" :src="row.avatar_url" />
              <span v-else class="color-dot" :style="{ background: row.accent_color || '#3279F9' }"></span>
              <div class="entity-names">
                <span class="entity-title">{{ row.name }}</span>
                <span v-if="track === 'admin' && row.harness_name && !String(row.name || '').includes(row.harness_name)" class="entity-sub">
                  {{ row.harness_name }}
                </span>
                <span v-else-if="track === 'player' && row.is_model_public && row.model_name" class="entity-sub">
                  {{ row.model_name }}
                </span>
              </div>
            </div>

            <div class="col-score right mono num">
              {{ row.matches > 0 ? `${row.rating}${lbSchema.primary_unit || ""}` : "待评测" }}
            </div>

            <div v-if="track === 'player'" class="col-extra right">
              <span v-if="row.matches > 0 && row.shadow_rank" class="shadow-rank-tag mono num">
                #{{ row.shadow_rank }} / {{ row.shadow_total }}
              </span>
              <span v-else class="muted-dash">—</span>
            </div>
            <div v-else-if="lbSchema.show_win_rate" class="col-extra right mono num" style="color: var(--text-secondary);">
              {{ row.matches > 0 ? `${row.win_rate}%` : "—" }}
            </div>

            <div class="col-action right" @click.stop>
              <button
                v-if="track === 'player' && row.matches > 0 && (row.shadow_standings || []).length"
                class="btn btn-ghost btn-sm"
                @click="openShadowModal(row)"
              >
                重排详情
              </button>
              <button class="btn btn-ghost btn-sm" @click="jumpToSingleReplays(row)">
                回放 →
              </button>
            </div>
          </div>
        </div>
        <div v-else class="empty-state">
          {{ track === "player" ? "暂无玩家上榜" : "暂无排行记录" }}
        </div>
      </div>

      <!-- K+1 Shadow Re-Ranking Modal (Clean, Scannable, Zero Scrolling for 5 rows) -->
      <div v-if="selectedShadowPlayer" class="modal-backdrop" @click.self="selectedShadowPlayer = null">
        <div class="modal-card shadow-modal">
          <div class="shadow-modal-head">
            <div style="display: flex; align-items: center; gap: 10px; flex-wrap: wrap;">
              <PlayerAvatar :src="selectedShadowPlayer.avatar_url" />
              <h2>{{ selectedShadowPlayer.name }}</h2>
              <span v-if="activeShadowView.shadow_rank" class="pill pill--accent mono num">
                入赛 #{{ activeShadowView.shadow_rank }} / {{ activeShadowView.shadow_total }}
              </span>
            </div>
            <button class="btn btn-ghost btn-sm" @click="selectedShadowPlayer = null">关闭</button>
          </div>

          <div v-if="shadowModalTabs.length > 1" class="segmented" style="margin: 18px 0 14px;">
            <button
              v-for="tab in shadowModalTabs"
              :key="tab.key"
              :class="{ active: shadowModalTab === tab.key }"
              @click="shadowModalTab = tab.key"
            >
              {{ tab.label }}
            </button>
          </div>

          <table v-if="(activeShadowView.shadow_standings || []).length" class="data-table shadow-table">
            <thead>
              <tr>
                <th style="width: 56px;">名次</th>
                <th>选手</th>
                <th class="right">重排分</th>
                <th class="right">变动</th>
                <th v-if="shadowModalTab === 'overall' && (arena?.modes?.length || 0) > 1">各模式分</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="s in activeShadowView.shadow_standings"
                :key="s.row_key"
                :class="{ 'row-player-highlight': s.is_player }"
              >
                <td class="mono num" style="font-weight: 500;">{{ s.rank || "—" }}</td>
                <td>
                  <div class="entity-cell">
                    <PlayerAvatar v-if="s.is_player" :src="s.avatar_url" :size="24" />
                    <span v-else class="color-dot" :style="{ background: s.accent_color || '#3279F9' }"></span>
                    <span style="font-weight: 500;">{{ s.name }}</span>
                    <span v-if="s.is_player" class="pill pill--accent">当前玩家</span>
                  </div>
                </td>
                <td class="right mono num" style="font-weight: 600;">
                  {{ s.matches > 0 ? s.rating : "—" }}
                </td>
                <td class="right mono num">
                  <template v-if="!s.is_player && s.rating_delta !== null && s.rating_delta !== undefined">
                    <span
                      :class="{
                        'delta-up': s.rating_delta > 0,
                        'delta-down': s.rating_delta < 0,
                        'delta-flat': s.rating_delta === 0,
                      }"
                    >
                      {{ s.rating_delta > 0 ? `+${s.rating_delta}` : s.rating_delta }}
                    </span>
                  </template>
                  <span v-else style="color: var(--text-muted);">—</span>
                </td>
                <td v-if="shadowModalTab === 'overall' && (arena?.modes?.length || 0) > 1">
                  <div class="sub-scores mono num">
                    <span v-for="m in arena.modes" :key="m.key" class="sub-score-item">
                      {{ m.label }} {{ s.sub_ratings?.[m.key]?.matches > 0 ? s.sub_ratings[m.key].rating : "—" }}
                    </span>
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
          <div v-else class="empty-state">暂无重排明细</div>

          <div class="shadow-modal-foot">
            <button class="btn btn-primary btn-sm" @click="openShadowPlayerReplays">
              查看该玩家回放 →
            </button>
          </div>
        </div>
      </div>

      <!-- TAB 2: Clean Match Replay List -->
      <div v-if="mainTab === 'matches'" class="section" style="margin-top: 32px;">
        <div class="mode-bar">
          <div class="segmented">
            <button :class="{ active: matchFilter.track === '' }" @click="setMatchTrack('')">全部</button>
            <button :class="{ active: matchFilter.track === 'player_ranked' }" @click="setMatchTrack('player_ranked')">玩家</button>
            <button :class="{ active: matchFilter.track === 'admin_benchmark' }" @click="setMatchTrack('admin_benchmark')">官方</button>
            <button :class="{ active: matchFilter.track === 'player_vs_official' }" @click="setMatchTrack('player_vs_official')">切磋</button>
          </div>

          <div style="display: flex; align-items: center; gap: 10px;">
            <select
              v-if="(arena.modes || []).length > 1"
              v-model="matchFilter.mode"
              class="select"
              style="width: 150px;"
              @change="loadFilteredMatches"
            >
              <option value="">全部模式</option>
              <option v-for="m in arena.modes" :key="m.key" :value="m.key">{{ m.label }}</option>
            </select>

            <button
              v-if="hasActiveMatchFilters"
              class="btn btn-ghost btn-sm"
              @click="resetMatchFilters"
            >
              重置筛选
            </button>
          </div>
        </div>

        <div v-if="arenaMatches.length" class="match-list">
          <div
            v-for="m in arenaMatches"
            :key="m.id"
            class="match-row"
            @click="router.push(`/matches/${m.id}`)"
          >
            <div class="match-main">
              <span class="color-dot" :style="{ background: matchWinnerColor(m) }"></span>
              <div class="match-left">
                <div class="match-headline">{{ arenaMatchHeadline(m) }}</div>
                <div class="match-sub">{{ arenaMatchSubtitle(m) }}</div>
              </div>
            </div>

            <span class="match-cta">观看 →</span>
          </div>
        </div>
        <div v-else class="empty-state">暂无对局回放</div>
      </div>

      <!-- TAB 3: Rules & Progressive API Brief -->
      <div v-if="mainTab === 'brief'" class="section" style="margin-top: 32px;">
        <div v-if="briefNotice" class="banner banner--success">{{ briefNotice }}</div>
        <div v-if="briefError" class="banner banner--error">{{ briefError }}</div>
        <div>
          <div class="section-head" style="margin-bottom: 14px;">
            <h2>赛场规则</h2>
            <div style="display: flex; gap: 8px;">
              <button
                v-if="authState.user?.is_admin && !editingBrief"
                class="btn btn-sm"
                @click="startEditBrief"
              >
                编辑规则
              </button>
              <template v-if="editingBrief">
                <button class="btn btn-primary btn-sm" :disabled="savingBrief" @click="saveInlineBrief">
                  {{ savingBrief ? "保存中…" : "保存" }}
                </button>
                <button class="btn btn-ghost btn-sm" @click="editingBrief = false">取消</button>
              </template>
            </div>
          </div>
          <textarea
            v-if="editingBrief"
            v-model="editBriefDraft"
            class="textarea"
            style="min-height: 360px;"
          ></textarea>
          <pre v-else class="code-block" style="white-space: pre-wrap;">{{ briefText || "加载中…" }}</pre>
        </div>

        <div v-if="starterCode" style="margin-top: 36px;">
          <div class="section-head" style="margin-bottom: 14px;">
            <h2>初始模板</h2>
            <button class="btn btn-sm" @click="copyText(starterCode)">复制模板</button>
          </div>
          <pre class="code-block">{{ starterCode }}</pre>
        </div>
      </div>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { apiRequest, authState } from "../lib/api";
import PlayerAvatar from "../components/PlayerAvatar.vue";

const route = useRoute();
const router = useRouter();
const slug = computed(() => String(route.params.slug || "boomerang"));

const arena = ref<any>(null);
const track = ref<"player" | "admin">("player");
const modeKey = ref("overall");
const mainTab = ref<"leaderboard" | "matches" | "brief">("leaderboard");

const leaderboard = ref<any>({});
const arenaMatches = ref<any[]>([]);
const benchmarks = ref<any[]>([]);
const myCharacters = ref<any[]>([]);

// Player Evaluation state & polling
const selectedCharSlug = ref("");
const evalPlan = ref<any>(null);
const activeEvalRun = ref<any>(null);
const evalStarting = ref(false);
let evalPollTimer: ReturnType<typeof setTimeout> | null = null;

// Optional single-match unranked practice vs official model
const showPracticeBar = ref(false);
const practiceMode = ref("duel");
const selectedBenchmarkId = ref<number | "">("");
const practiceBusy = ref(false);

const actionError = ref("");
const actionNotice = ref("");

// Leaderboard search & K+1 shadow detail modal
const lbSearch = ref("");
const selectedShadowPlayer = ref<any>(null);
const shadowModalTab = ref("overall");

function openShadowModal(row: any) {
  selectedShadowPlayer.value = row;
  shadowModalTab.value = modeKey.value === "overall" && row?.mode_shadows ? "overall" : modeKey.value;
}

function openShadowPlayerReplays() {
  const p = selectedShadowPlayer.value;
  selectedShadowPlayer.value = null;
  if (p) jumpToSingleReplays(p);
}

const shadowModalTabs = computed(() => {
  const row = selectedShadowPlayer.value;
  if (!row || !row.mode_shadows) return [];
  const tabs = [{ key: "overall", label: "综合总榜" }];
  for (const m of arena.value?.modes || []) {
    if (row.mode_shadows[m.key]) {
      tabs.push({ key: m.key, label: m.label || m.key });
    }
  }
  return tabs;
});

const activeShadowView = computed(() => {
  const row = selectedShadowPlayer.value;
  if (!row) return { shadow_standings: [] };
  if (shadowModalTab.value !== "overall" && row.mode_shadows?.[shadowModalTab.value]) {
    return row.mode_shadows[shadowModalTab.value];
  }
  return row;
});

// Match Replay Finder filters
const matchFilter = ref({
  track: "",
  mode: "",
  benchmarkIds: [] as number[],
  characterSlugs: [] as string[],
});

const briefText = ref("");
const starterCode = ref("");
const editingBrief = ref(false);
const editBriefDraft = ref("");
const savingBrief = ref(false);
const briefNotice = ref("");
const briefError = ref("");

const isSoloArena = computed(() => {
  const modes = arena.value?.modes || [];
  return modes.length > 0 && modes.every((m: any) => Number(m.player_count) === 1);
});

const isEvalRunning = computed(
  () => activeEvalRun.value && (activeEvalRun.value.status === "pending" || activeEvalRun.value.status === "running")
);

const lbSchema = computed(() => leaderboard.value?.leaderboard_schema || {
  primary_label: "分数",
  primary_unit: "",
  higher_is_better: true,
  show_ci: false,
  show_win_rate: true,
  show_avg_score: true,
  matches_label: "对局",
  extra_columns: [],
});

const mySubmittedChars = computed(() =>
  myCharacters.value.filter((c) =>
    (c.active_submissions || []).some((s: any) => s.arena_slug === slug.value)
  )
);

const filteredLeaderboardRows = computed(() => {
  const rows = leaderboard.value?.entries || [];
  const kw = lbSearch.value.trim().toLowerCase();
  if (!kw) return rows;
  return rows.filter((r: any) => {
    const hay = `${r.name || ""} ${r.model_name || ""} ${r.harness_name || ""}`.toLowerCase();
    return hay.includes(kw);
  });
});

const hasActiveMatchFilters = computed(
  () =>
    Boolean(
      matchFilter.value.track ||
        matchFilter.value.mode ||
        matchFilter.value.benchmarkIds.length ||
        matchFilter.value.characterSlugs.length
    )
);

function cleanParticipantName(name: string) {
  return String(name || "").replace(/\[官模\]\s*/g, "").trim();
}

function matchWinnerColor(m: any) {
  const parts = m.participants || [];
  const win = parts.find((p: any) => p.is_winner);
  return win?.color || parts[0]?.color || "#3279F9";
}

function arenaMatchHeadline(m: any) {
  const parts = m.participants || [];
  const raw = cleanParticipantName(m.summary);
  if (raw && !/(reason=|scores?=|\/[a-z0-9_-]+:)/i.test(raw)) {
    return raw;
  }
  const winners = parts.filter((p: any) => p.is_winner).map((p: any) => cleanParticipantName(p.display_name)).filter(Boolean);
  if (winners.length === 1) return `${winners[0]} 胜出`;
  if (winners.length > 1) return `${winners.join(" / ")} 并列胜出`;
  if (parts.length === 1) {
    const p = parts[0];
    return `${cleanParticipantName(p.display_name)}${p.score !== undefined ? ` · ${p.score} 分` : ""}`;
  }
  return arena.value?.name || "对局回放";
}

function arenaMatchSubtitle(m: any) {
  const mode = modeLabelFor(m.mode_key);
  const parts = (m.participants || []).map((p: any) => cleanParticipantName(p.display_name)).filter(Boolean);
  if (parts.length === 2) return `${mode} · ${parts[0]} vs ${parts[1]}`;
  if (parts.length > 2) return `${mode} · ${parts.length} 人对局`;
  return mode;
}

function modeLabelFor(mkey: string) {
  const found = (arena.value?.modes || []).find((m: any) => m.key === mkey);
  return found?.label || mkey;
}

function setMatchTrack(t: string) {
  matchFilter.value.track = t;
  if (t === "admin_benchmark") {
    matchFilter.value.characterSlugs = [];
  }
  loadFilteredMatches();
}

function jumpToSingleReplays(row: any) {
  matchFilter.value.mode = modeKey.value === "overall" ? "" : modeKey.value;
  if (row.is_reference || track.value === "admin") {
    matchFilter.value.benchmarkIds = [Number(row.entity_id)];
    matchFilter.value.characterSlugs = [];
    matchFilter.value.track = "admin_benchmark";
  } else {
    matchFilter.value.characterSlugs = [String(row.slug)];
    matchFilter.value.benchmarkIds = [];
    matchFilter.value.track = "player_ranked";
  }
  mainTab.value = "matches";
  loadFilteredMatches();
}

function resetMatchFilters() {
  matchFilter.value = { track: "", mode: "", benchmarkIds: [], characterSlugs: [] };
  loadFilteredMatches();
}

function stopEvalPolling() {
  if (evalPollTimer) {
    clearTimeout(evalPollTimer);
    evalPollTimer = null;
  }
}

async function pollEvalRun(runId: number) {
  stopEvalPolling();
  try {
    const res = await apiRequest(`/api/v1/player-eval-runs/${runId}`);
    activeEvalRun.value = res.run;
    if (res.run.status === "pending" || res.run.status === "running") {
      evalPollTimer = setTimeout(() => pollEvalRun(runId), 800);
    } else if (res.run.status === "completed") {
      actionNotice.value = `评测完成，「${res.run.character_name}」已更新排名。`;
      await Promise.all([loadLeaderboard(), loadFilteredMatches()]);
    }
  } catch (e: any) {
    actionError.value = e.message || "获取评测进度失败";
  }
}

async function loadExistingEvalRuns() {
  if (!authState.user) {
    activeEvalRun.value = null;
    return;
  }
  try {
    const res = await apiRequest(`/api/v1/arenas/${slug.value}/player-eval`);
    const running = (res.runs || []).find((r: any) => r.status === "pending" || r.status === "running");
    if (running) {
      activeEvalRun.value = running;
      pollEvalRun(running.id);
    }
  } catch {}
}

async function loadEvalPlan() {
  evalPlan.value = null;
  if (!authState.user || !selectedCharSlug.value) return;
  try {
    evalPlan.value = await apiRequest(`/api/v1/arenas/${slug.value}/player-eval/plan`, {
      method: "POST",
      body: { character_slug: selectedCharSlug.value },
    });
  } catch {
    evalPlan.value = null;
  }
}

async function startPlayerEval() {
  if (!selectedCharSlug.value) return;
  actionError.value = "";
  actionNotice.value = "";
  evalStarting.value = true;
  try {
    const res = await apiRequest(`/api/v1/arenas/${slug.value}/player-eval`, {
      method: "POST",
      body: { character_slug: selectedCharSlug.value },
    });
    activeEvalRun.value = res.run;
    track.value = "player";
    pollEvalRun(res.run.id);
  } catch (e: any) {
    actionError.value = e.message || "无法启动评测";
  } finally {
    evalStarting.value = false;
  }
}

async function cancelPlayerEval() {
  if (!activeEvalRun.value) return;
  try {
    const res = await apiRequest(`/api/v1/player-eval-runs/${activeEvalRun.value.id}/cancel`, { method: "POST" });
    activeEvalRun.value = res.run;
    actionNotice.value = res.notice || "已取消评测";
  } catch (e: any) {
    actionError.value = e.message || "取消失败";
  }
}

async function loadFilteredMatches() {
  const params = new URLSearchParams();
  params.set("arena", slug.value);
  params.set("limit", "40");
  if (matchFilter.value.track) params.set("track", matchFilter.value.track);
  if (matchFilter.value.mode) params.set("mode", matchFilter.value.mode);
  if (matchFilter.value.benchmarkIds.length) {
    params.set("benchmark_entries", matchFilter.value.benchmarkIds.join(","));
  }
  if (matchFilter.value.characterSlugs.length) {
    params.set("characters", matchFilter.value.characterSlugs.join(","));
  }
  const mRes = await apiRequest(`/api/v1/matches?${params.toString()}`);
  arenaMatches.value = mRes.matches || [];
}

async function loadLeaderboard() {
  leaderboard.value = await apiRequest(
    `/api/v1/arenas/${slug.value}/leaderboard?track=${track.value}&mode=${modeKey.value}`
  );
  if (leaderboard.value?.mode_key) {
    modeKey.value = leaderboard.value.mode_key;
  }
}

async function loadAll() {
  stopEvalPolling();
  const [aRes, bRes] = await Promise.all([
    apiRequest(`/api/v1/arenas/${slug.value}`),
    apiRequest(`/api/v1/arenas/${slug.value}/benchmarks`),
  ]);
  arena.value = aRes.arena;
  benchmarks.value = bRes.entries || [];
  if (arena.value?.modes?.length) {
    practiceMode.value = arena.value.modes[0].key;
    modeKey.value = arena.value.modes.length > 1 ? "overall" : arena.value.modes[0].key;
  }
  if (benchmarks.value.length) {
    selectedBenchmarkId.value = benchmarks.value[0].id;
  }
  await Promise.all([loadLeaderboard(), loadFilteredMatches(), loadMyChars(), loadExistingEvalRuns()]);

  const qChar = String(route.query.char || "");
  if (qChar && mySubmittedChars.value.some((c) => c.slug === qChar)) {
    selectedCharSlug.value = qChar;
    await loadEvalPlan();
    if (route.query.autoEval === "1" && !isEvalRunning.value) {
      startPlayerEval();
    }
  }
}

async function loadMyChars() {
  if (!authState.user) {
    myCharacters.value = [];
    selectedCharSlug.value = "";
    evalPlan.value = null;
    return;
  }
  const cRes = await apiRequest("/api/v1/characters?mine=1");
  myCharacters.value = cRes.characters || [];
  if (mySubmittedChars.value.length && !mySubmittedChars.value.some((c) => c.slug === selectedCharSlug.value)) {
    selectedCharSlug.value = mySubmittedChars.value[0].slug;
  }
  await loadEvalPlan();
}

async function loadBrief() {
  if (briefText.value) return;
  const [b, s] = await Promise.all([
    apiRequest(`/api/v1/arenas/${slug.value}/brief`),
    apiRequest(`/api/v1/arenas/${slug.value}/starter`),
  ]);
  briefText.value = b.brief_md || "";
  starterCode.value = s.starter_code || "";
}

function startEditBrief() {
  briefNotice.value = "";
  briefError.value = "";
  editBriefDraft.value = briefText.value;
  editingBrief.value = true;
}

async function saveInlineBrief() {
  if (!arena.value?.version_id) return;
  briefNotice.value = "";
  briefError.value = "";
  savingBrief.value = true;
  try {
    const res = await apiRequest(`/api/v1/admin/arenas/versions/${arena.value.version_id}/prompt`, {
      method: "PATCH",
      body: { brief_md: editBriefDraft.value },
    });
    briefText.value = res.brief_md;
    editingBrief.value = false;
    briefNotice.value = "规则已保存。";
  } catch (e: any) {
    briefError.value = e.message || "保存失败";
  } finally {
    savingBrief.value = false;
  }
}

function switchTrack(t: "player" | "admin") {
  track.value = t;
  lbSearch.value = "";
  loadLeaderboard();
}

function switchMode(m: string) {
  modeKey.value = m;
  loadLeaderboard();
}

async function triggerChallengeOfficial() {
  actionError.value = "";
  practiceBusy.value = true;
  try {
    const res = await apiRequest(`/api/v1/arenas/${slug.value}/matches/challenge-benchmark`, {
      method: "POST",
      body: {
        character_slug: selectedCharSlug.value,
        benchmark_entry_id: selectedBenchmarkId.value,
        mode_key: practiceMode.value,
      },
    });
    router.push(`/matches/${res.match.id}`);
  } catch (e: any) {
    actionError.value = e.message || "切磋失败";
  } finally {
    practiceBusy.value = false;
  }
}

function copyText(txt: string) {
  navigator.clipboard?.writeText(txt);
}

watch(() => authState.user?.id, () => {
  loadMyChars();
  loadExistingEvalRuns();
});
watch(() => authState.user?.avatar_url, () => {
  if (track.value === "player" && arena.value) void loadLeaderboard();
});
watch(slug, () => {
  briefText.value = "";
  starterCode.value = "";
  activeEvalRun.value = null;
  actionNotice.value = "";
  actionError.value = "";
  showPracticeBar.value = false;
  resetMatchFilters();
  loadAll();
});

onMounted(loadAll);
onBeforeUnmount(stopEvalPolling);
</script>

<style scoped>
.back-link {
  font-size: 13.5px;
  color: var(--text-muted);
  transition: color 150ms ease-out;
}

.back-link:hover {
  color: var(--text);
}

.action-strip {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  margin-bottom: 24px;
}

.practice-drawer {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  margin-bottom: 24px;
  padding: 14px 18px;
  background: var(--surface);
  border-radius: var(--radius-md);
}

.eval-progress-panel {
  padding: 18px 22px;
  margin-bottom: 24px;
  background: var(--surface);
  border-radius: var(--radius-md);
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.eval-progress-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.progress-track {
  width: 100%;
  height: 5px;
  border-radius: var(--radius-pill);
  background: var(--surface-high);
  overflow: hidden;
}

.progress-fill {
  height: 100%;
  background: var(--primary);
  border-radius: var(--radius-pill);
  transition: width 240ms ease-out;
}

.progress-fill--done {
  background: var(--success);
}

.progress-fill--err {
  background: var(--danger);
}

.mode-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
  margin-bottom: 24px;
}

/* Clean Minimalist Leaderboard List */
.lb-list {
  display: flex;
  flex-direction: column;
}

.lb-head,
.lb-row {
  display: grid;
  grid-template-columns: 56px minmax(0, 1.8fr) 120px 110px 160px;
  align-items: center;
  gap: 16px;
  padding: 0 16px;
}

.lb-list--compact .lb-head,
.lb-list--compact .lb-row {
  grid-template-columns: 56px minmax(0, 1.8fr) 120px 140px;
}

.lb-head {
  padding-bottom: 12px;
  font-size: 12.5px;
  color: var(--text-muted);
  border-bottom: 1px solid var(--hairline);
}

.lb-head .col-rank,
.lb-head .col-score {
  font-size: 12.5px;
  font-weight: 400;
  color: var(--text-muted);
}

.lb-row {
  padding-top: 18px;
  padding-bottom: 18px;
  border-bottom: 1px solid var(--hairline);
  border-radius: 14px;
  transition: background-color 150ms ease-out;
}

.lb-row.clickable {
  cursor: pointer;
}

.lb-row:hover {
  background: var(--surface);
}

.right {
  text-align: right;
}

.col-rank {
  font-size: 15px;
  font-weight: 500;
  color: var(--text-muted);
}

.col-entity {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
}

.entity-names {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.entity-title {
  font-size: 15.5px;
  font-weight: 500;
  color: var(--text);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.entity-sub {
  font-size: 12.5px;
  color: var(--text-muted);
  margin-top: 2px;
}

.col-score {
  font-size: 16px;
  font-weight: 600;
  color: var(--text);
}

.shadow-rank-tag {
  display: inline-flex;
  align-items: center;
  padding: 4px 10px;
  border-radius: var(--radius-pill);
  background: var(--accent-tint);
  color: var(--accent);
  font-size: 12.5px;
  font-weight: 500;
}

.muted-dash {
  color: var(--text-muted);
}

.col-action {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 4px;
}

/* Match List inside Arena Detail */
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
  padding: 18px 16px;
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

.match-left {
  min-width: 0;
}

.match-headline {
  font-size: 15px;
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
}

.match-row:hover .match-cta {
  color: var(--text);
}

/* Clean K+1 Shadow Modal */
.modal-backdrop {
  position: fixed;
  inset: 0;
  background: rgba(18, 19, 23, 0.36);
  backdrop-filter: blur(6px);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  z-index: 900;
}

.shadow-modal {
  width: min(860px, 100%);
  max-height: 86vh;
  overflow-y: auto;
  background: var(--bg);
  border: 1px solid var(--hairline);
  border-radius: 24px;
  padding: 28px 32px;
  box-shadow: 0 24px 64px rgba(18, 19, 23, 0.18);
}

.shadow-modal-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
}

.shadow-table td {
  padding: 13px 12px;
}

.entity-cell {
  display: flex;
  align-items: center;
  gap: 10px;
}

.sub-scores {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 12px;
  color: var(--text-secondary);
}

.sub-score-item {
  white-space: nowrap;
}

.shadow-modal-foot {
  display: flex;
  justify-content: flex-end;
  margin-top: 20px;
  padding-top: 16px;
  border-top: 1px solid var(--hairline);
}

.row-player-highlight {
  background: var(--accent-tint);
}

.delta-up {
  color: var(--success);
  font-weight: 500;
}

.delta-down {
  color: var(--danger);
  font-weight: 500;
}

.delta-flat {
  color: var(--text-muted);
}

@media (max-width: 768px) {
  .lb-head,
  .lb-row {
    grid-template-columns: 40px minmax(0, 1fr) 84px auto;
  }
  .col-extra {
    display: none;
  }
  .match-row {
    grid-template-columns: 1fr auto;
  }
  .match-players {
    grid-column: 1 / -1;
  }
}
</style>
