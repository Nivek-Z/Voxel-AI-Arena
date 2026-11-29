<template>
  <div class="page-shell page-shell--wide">
    <div v-if="error" class="banner banner--error">{{ error }}</div>
    <div v-else-if="!replay" class="empty-state">加载 3D 体素回放中…</div>

    <template v-else>
      <div class="section-head" style="margin-bottom: 28px;">
        <div>
          <RouterLink :to="backPath" class="back-link">← 返回</RouterLink>
          <h1 style="margin-top: 8px;">{{ headerTitle }}</h1>
          <div class="replay-meta-line">
            <span v-if="matchInfo">{{ takingOver ? '单局体验' : trackLabel }}</span>
            <span v-if="isPreview" style="color: var(--warning);">草稿门禁预览</span>
            <span v-if="matchInfo || isPreview">·</span>
            <span class="mono">Seed {{ replay.seed }}</span>
          </div>
        </div>
        <div v-if="!takingOver" class="summary-text">{{ replay.result?.summary }}</div>
      </div>

      <ReplayTakeover
        v-if="takeover && matchInfo"
        :key="matchInfo.id"
        :match-id="matchInfo.id"
        :options="takeover"
        @active="takingOver = $event"
      />

      <div v-if="!takingOver" class="theater-layout">
        <div>
          <!-- Protocol 1: Universal 3D Voxel Scene-Graph -->
          <VoxelReplayTheater
            v-if="replayProtocol === 'voxel-scene-v1'"
            ref="theaterRef"
            :replay="replay"
            :voxel-models="voxelModels"
            @tick-change="activeTick = $event"
          />

          <!-- Protocol 2: Structured Benchmark / Speedup Metrics Report -->
          <div v-else-if="replayProtocol === 'metrics-report-v1'" class="metrics-report">
            <div v-if="summaryMetricEntries.length" class="metrics-kpis">
              <div v-for="[k, v] in summaryMetricEntries" :key="k" class="metric-cell">
                <div class="metric-label">{{ k }}</div>
                <div class="metric-val mono num">{{ v }}</div>
              </div>
            </div>
            <table class="data-table">
              <thead>
                <tr>
                  <th>测试用例 / 负载</th>
                  <th>状态</th>
                  <th class="right">基线耗时</th>
                  <th class="right">实测耗时</th>
                  <th class="right">加速比</th>
                  <th class="right">得分</th>
                  <th>说明</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="(c, idx) in replay.cases || []" :key="idx">
                  <td class="mono" style="font-weight: 500;">{{ c.name }}</td>
                  <td>
                    <span class="pill" :class="c.passed ? 'pill--success' : 'pill--danger'">
                      {{ c.passed ? "通过" : "失败" }}
                    </span>
                  </td>
                  <td class="right mono num">{{ c.baseline_ms !== undefined ? `${c.baseline_ms} ms` : "—" }}</td>
                  <td class="right mono num">{{ c.elapsed_ms !== undefined ? `${c.elapsed_ms} ms` : "—" }}</td>
                  <td class="right mono num">{{ c.speedup !== undefined ? `${c.speedup}×` : "—" }}</td>
                  <td class="right mono num" style="font-weight: 600;">{{ c.score !== undefined ? c.score : "—" }}</td>
                  <td style="font-size: 12.5px; color: var(--text-secondary);">{{ c.detail || "" }}</td>
                </tr>
              </tbody>
            </table>
          </div>

          <!-- Protocol 3: Pluggable High-Fidelity Viewer Template OR Inline Custom HTML -->
          <div v-else-if="replayProtocol === 'custom-html-v1'" class="custom-html-wrap">
            <div v-if="viewerTemplates.length > 1" class="viewer-switcher">
              <div class="segmented">
                <button
                  v-for="vt in viewerTemplates"
                  :key="vt.key"
                  :class="{ active: activeViewerKey === vt.key }"
                  @click="activeViewerKey = vt.key"
                >
                  {{ vt.label }}
                </button>
              </div>
              <span style="font-size: 12.5px; color: var(--text-secondary);">竞技场专属高精回放器</span>
            </div>
            <div class="stage-frame custom-html-stage">
              <iframe
                v-if="activeTemplateUrl"
                ref="customIframeRef"
                :key="activeTemplateUrl"
                class="custom-html-frame"
                sandbox="allow-scripts allow-same-origin"
                :src="activeTemplateUrl"
                title="Custom Arena Replay Viewer"
                @load="postReplayToIframe"
              ></iframe>
              <iframe
                v-else
                class="custom-html-frame"
                sandbox="allow-scripts"
                :srcdoc="customHtmlSrcdoc"
                title="Custom Arena Replay Viewer"
              ></iframe>
            </div>
          </div>
        </div>

        <aside class="theater-side">
          <div>
            <h2 style="margin-bottom: 12px;">{{ liveActors.length ? "参赛角色" : "参赛方与成绩" }}</h2>
            <div v-if="liveActors.length" class="actor-list">
              <div
                v-for="a in liveActors"
                :key="a.seat"
                class="actor-row"
                :class="{ 'actor-row--dead': !a.alive }"
              >
                <div class="actor-main">
                  <span class="color-dot" :style="{ background: a.color }"></span>
                  <span style="font-weight: 600;">{{ a.name }}</span>
                  <span v-if="a.isWinner" class="pill pill--success">胜出</span>
                  <span v-else-if="!a.alive" class="pill pill--danger">淘汰</span>
                  <span v-else-if="a.stealth" class="pill">草丛隐身</span>
                </div>
                <div class="actor-stats mono num">
                  <span>#{{ a.finalRank }}</span>
                  <span v-if="a.kills !== undefined">{{ a.kills }} 杀</span>
                  <span>{{ a.finalScore }} 分</span>
                </div>
              </div>
            </div>
            <div v-else class="actor-list">
              <div v-for="p in fallbackParticipants" :key="p.seat" class="actor-row">
                <div class="actor-main">
                  <span class="color-dot" :style="{ background: p.color }"></span>
                  <span style="font-weight: 600;">{{ p.name }}</span>
                  <span v-if="p.isWinner" class="pill pill--success">胜出</span>
                </div>
                <div class="actor-stats mono num">
                  <span>#{{ p.finalRank }}</span>
                  <span>{{ p.finalScore }} 分</span>
                </div>
              </div>
              <div style="font-size: 12.5px; color: var(--text-secondary); margin-top: 10px;">
                工程 / 物理场景（无体素角色）
              </div>
            </div>
          </div>

          <div style="margin-top: 32px;">
            <h2 style="margin-bottom: 12px;">战局事件流</h2>
            <div v-if="!events.length" style="color: var(--text-secondary); font-size: 13px;">无关键事件</div>
            <div v-else class="event-list">
              <button
                v-for="(ev, idx) in events"
                :key="idx"
                class="event-row"
                :class="{ active: Math.abs((ev.t || 0) - activeTick) <= 4 }"
                @click="seekToEvent(ev.t || 0)"
              >
                <span class="mono num ev-time">{{ ((ev.t || 0) / (replay.tick_rate || 20)).toFixed(1) }}s</span>
                <span class="ev-text">{{ ev.text || ev.verdict || ev.detail || ev.scenario || "事件" }}</span>
              </button>
            </div>
          </div>
        </aside>
      </div>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch } from "vue";
import { useRoute } from "vue-router";
import { apiRequest } from "../lib/api";
import ReplayTakeover from "../components/ReplayTakeover.vue";
import VoxelReplayTheater from "../components/VoxelReplayTheater.vue";

const route = useRoute();
const isPreview = computed(() => route.name === "draft-preview");
const replayUrl = computed(() => {
  if (route.name === "draft-preview") return `/api/v1/admin/arenas/drafts/${route.params.versionId}/preview-replay`;
  if (route.name === "match-replay") return `/api/v1/matches/${route.params.id}/replay`;
  return null;
});
const theaterRef = ref<InstanceType<typeof VoxelReplayTheater> | null>(null);
const customIframeRef = ref<HTMLIFrameElement | null>(null);

const replay = shallowRef<any>(null);
const matchInfo = shallowRef<any>(null);
const voxelModels = shallowRef<Record<string, any>>({});
const viewerAssetsBase = ref("");
const activeViewerKey = ref("");
const error = ref("");
const activeTick = ref(0);
const takeover = shallowRef<any>(null);
const takingOver = ref(false);

const backPath = computed(() => {
  if (isPreview.value) return "/admin";
  if (matchInfo.value?.arena_archived) return "/matches";
  return matchInfo.value ? `/arenas/${matchInfo.value.arena_slug}` : "/";
});

const headerTitle = computed(() => {
  if (isPreview.value) return `草案预览 · ${replay.value?.arena_slug}`;
  return `对局 #${matchInfo.value?.id} · ${matchInfo.value?.arena_name}`;
});

const trackLabel = computed(() => {
  const t = matchInfo.value?.track;
  if (t === "player_ranked") return "玩家评测";
  if (t === "admin_benchmark") return "管理员基准";
  if (t === "player_vs_official") return "单局切磋（不计分）";
  return t || "";
});

const trackClass = computed(() => {
  const t = matchInfo.value?.track;
  if (t === "admin_benchmark") return "pill--accent";
  if (t === "player_vs_official") return "pill--warning";
  return "";
});

const events = computed(() => replay.value?.events || []);

const replayProtocol = computed(() => replay.value?.protocol || "voxel-scene-v1");

const summaryMetricEntries = computed(() => Object.entries(replay.value?.summary_metrics || {}));

const viewerTemplates = computed(() => {
  if (!replay.value || replayProtocol.value !== "custom-html-v1") return [];
  if (Array.isArray(replay.value.viewer_templates) && replay.value.viewer_templates.length) {
    return replay.value.viewer_templates.map((t: any, idx: number) => ({
      key: String(t.key || idx),
      label: String(t.label || t.key || `视图 ${idx + 1}`),
      path: String(t.path),
    }));
  }
  if (replay.value.viewer_template) {
    return [{ key: "default", label: "高精回放", path: String(replay.value.viewer_template) }];
  }
  return [];
});

const activeTemplateUrl = computed(() => {
  if (!viewerAssetsBase.value || !viewerTemplates.value.length) return "";
  const chosen = viewerTemplates.value.find((t: any) => t.key === activeViewerKey.value) || viewerTemplates.value[0];
  return chosen ? `${viewerAssetsBase.value}${chosen.path}` : "";
});

function postReplayToIframe() {
  const win = customIframeRef.value?.contentWindow;
  if (!win || !replay.value) return;
  const rawPayload = JSON.parse(JSON.stringify(replay.value.payload ?? replay.value));
  const rawMatch = matchInfo.value ? JSON.parse(JSON.stringify(matchInfo.value)) : null;
  win.postMessage(
    {
      type: "VOXEL_ARENA_REPLAY",
      payload: rawPayload,
      summary: String(replay.value.result?.summary || ""),
      match: rawMatch,
    },
    "*"
  );
}

function handleViewerMessage(ev: MessageEvent) {
  if (ev.data && ev.data.type === "VOXEL_ARENA_VIEWER_READY") {
    postReplayToIframe();
  }
}

function seekToEvent(tick: number) {
  if (replayProtocol.value === "custom-html-v1") {
    const win = customIframeRef.value?.contentWindow;
    if (win) {
      win.postMessage({ type: "VOXEL_ARENA_SEEK", t: tick, seconds: tick / (replay.value?.tick_rate || 30) }, "*");
    }
    return;
  }
  theaterRef.value?.seekTo(tick);
}

const customHtmlSrcdoc = computed(() => {
  if (!replay.value || replayProtocol.value !== "custom-html-v1") return "";
  const rawHtml = String(replay.value.html || "");
  const safePayload = JSON.stringify(replay.value.payload ?? replay.value).replace(/<\//g, "<\\/");
  const inject = `<script>window.__REPLAY_DATA__ = ${safePayload};<` + `/script>`;
  if (rawHtml.includes("</head>")) {
    return rawHtml.replace("</head>", `${inject}</head>`);
  }
  return `${inject}\n${rawHtml}`;
});

const liveActors = computed(() => {
  if (!replay.value) return [];
  const frames = replay.value.frames || [];
  const frame = frames[Math.min(activeTick.value, Math.max(0, frames.length - 1))] || {};
  const bySeat = new Map<number, any>();
  for (const a of frame.actors || []) bySeat.set(a.seat, a);
  const ranks = replay.value.result?.ranks || [];
  const scores = replay.value.result?.scores || [];
  const winners = new Set(replay.value.result?.winner_seats || []);

  return (replay.value.actors_meta || []).map((m: any) => {
    const live = bySeat.get(m.seat) || {};
    return {
      seat: m.seat,
      name: m.name,
      color: m.color || "#0F62FE",
      alive: live.alive !== false,
      stealth: Boolean(live.stealth),
      kills: live.kills,
      finalRank: ranks[m.seat] ?? "—",
      finalScore: scores[m.seat] ?? 0,
      isWinner: winners.has(m.seat),
    };
  });
});

const fallbackParticipants = computed(() => {
  if (!replay.value) return [];
  const winners = new Set(replay.value.result?.winner_seats || []);
  const ranks = replay.value.result?.ranks || [];
  const scores = replay.value.result?.scores || [];
  if (matchInfo.value?.participants?.length) {
    return matchInfo.value.participants.map((p: any) => ({
      seat: p.seat,
      name: p.display_name,
      color: p.color || "#0F62FE",
      finalRank: p.rank ?? ranks[p.seat] ?? 1,
      finalScore: p.score ?? scores[p.seat] ?? 0,
      isWinner: Boolean(p.is_winner || winners.has(p.seat)),
    }));
  }
  return scores.map((sc: number, idx: number) => ({
    seat: idx,
    name: `参赛席位 #${idx + 1}`,
    color: "#0F62FE",
    finalRank: ranks[idx] ?? 1,
    finalScore: sc,
    isWinner: winners.has(idx),
  }));
});

watch(replayUrl, async (url, _, onCleanup) => {
  if (!url) return;
  let stale = false;
  onCleanup(() => { stale = true; });
  replay.value = null;
  matchInfo.value = null;
  takeover.value = null;
  takingOver.value = false;
  error.value = "";
  activeTick.value = 0;
  activeViewerKey.value = "";
  try {
    const data = await apiRequest(url);
    if (stale) return;
    matchInfo.value = data.match ?? null;
    takeover.value = data.takeover ?? null;
    replay.value = data.replay;
    voxelModels.value = data.voxel_models || {};
    viewerAssetsBase.value = data.viewer_assets_base || "";
    if (viewerTemplates.value.length) {
      activeViewerKey.value = viewerTemplates.value[0].key;
    }
  } catch (e: any) {
    if (!stale) error.value = e.message || "无法加载回放";
  }
}, { immediate: true });

onMounted(() => window.addEventListener("message", handleViewerMessage));
onBeforeUnmount(() => {
  window.removeEventListener("message", handleViewerMessage);
});
</script>

<style scoped>
.back-link {
  font-size: 13.5px;
  color: var(--text-muted);
}

.back-link:hover {
  color: var(--text);
}

.replay-meta-line {
  margin-top: 8px;
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13.5px;
  color: var(--text-muted);
}

.summary-text {
  font-size: 14px;
  font-weight: 500;
  color: var(--text-secondary);
}

.theater-layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 320px;
  gap: 32px;
  align-items: start;
}

@media (max-width: 1024px) {
  .theater-layout {
    grid-template-columns: 1fr;
  }
}

.actor-list {
  display: flex;
  flex-direction: column;
}

.actor-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 12px 0;
  border-bottom: 1px solid var(--hairline);
}

.actor-row--dead {
  opacity: 0.55;
}

.actor-main {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.actor-stats {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 12.5px;
  color: var(--text-secondary);
  flex-shrink: 0;
}

.event-list {
  display: flex;
  flex-direction: column;
  max-height: 320px;
  overflow-y: auto;
}

.event-row {
  display: flex;
  align-items: baseline;
  gap: 12px;
  padding: 10px 8px;
  border: none;
  border-bottom: 1px solid var(--hairline);
  background: transparent;
  text-align: left;
  cursor: pointer;
  transition: background-color 150ms ease-out;
}

.event-row:hover,
.event-row.active {
  background: var(--surface);
}

.ev-time {
  font-size: 12px;
  color: var(--text-secondary);
  width: 42px;
  flex-shrink: 0;
}

.ev-text {
  font-size: 13px;
  color: var(--text);
}

.metrics-report {
  display: flex;
  flex-direction: column;
  gap: 24px;
}

.metrics-kpis {
  display: flex;
  flex-wrap: wrap;
  gap: 24px;
  padding: 20px 24px;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
}

.metric-label {
  font-size: 12px;
  color: var(--text-secondary);
}

.metric-val {
  font-size: 20px;
  font-weight: 600;
  margin-top: 4px;
}

.custom-html-wrap {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.viewer-switcher {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.custom-html-stage {
  width: 100%;
  aspect-ratio: 16 / 10.2;
  min-height: 440px;
  max-height: 76vh;
  overflow: hidden;
  background: #0d1520;
}

.custom-html-frame {
  width: 100%;
  height: 100%;
  border: none;
  display: block;
}
</style>
