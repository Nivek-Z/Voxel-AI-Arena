<template>
  <div class="page-shell">
    <div v-if="!authState.user?.is_admin" class="empty-state">
      此页面仅对管理员开放（可用演示账号 admin / admin123 登录）。
    </div>

    <template v-else>
      <div class="section-head">
        <h1>管理台</h1>
        <div class="segmented">
          <button :class="{ active: tab === 'benchmarks' }" @click="tab = 'benchmarks'">官模基准</button>
          <button :class="{ active: tab === 'drafts' }" @click="tab = 'drafts'">竞技场管理</button>
        </div>
      </div>

      <div v-if="notice" class="banner banner--success" style="margin-top: 20px;">{{ notice }}</div>
      <div v-if="errMsg" class="banner banner--error" style="margin-top: 20px;">{{ errMsg }}</div>

      <!-- Live Background Tournament Progress Strip -->
      <div v-if="activeRun && (activeRun.status === 'pending' || activeRun.status === 'running')" class="progress-panel">
        <div class="section-head" style="margin-bottom: 12px;">
          <div style="display: flex; align-items: center; gap: 12px;">
            <span style="font-weight: 500;">{{ activeRun.arena_name }} 统一开赛中</span>
            <span class="mono num" style="font-size: 13px; color: var(--text-muted);">
              {{ activeRun.completed_matches }} / {{ activeRun.total_matches }} 局 ({{ activeRun.progress_pct }}%)
            </span>
          </div>
          <button class="btn btn-sm btn-danger" @click="cancelActiveRun">取消开赛</button>
        </div>

        <div class="progress-track">
          <div class="progress-fill" :style="{ width: activeRun.progress_pct + '%' }"></div>
        </div>
      </div>

      <!-- TAB 1: Clean Admin Benchmark Entries & Unified Tournament -->
      <div v-if="tab === 'benchmarks'" class="section" style="margin-top: 32px;">
        <div class="section-head">
          <select v-model="selectedArena" class="select" style="width: 220px;" @change="onArenaChanged">
            <option v-for="a in arenas" :key="a.slug" :value="a.slug">{{ a.name }}</option>
          </select>

          <div style="display: flex; gap: 8px; flex-wrap: wrap;">
            <a v-if="tournamentSchema?.practice_kit_url" class="btn" :href="tournamentSchema.practice_kit_url">下载选手包</a>
            <button class="btn" @click="showManualModal = true">手动提交</button>
            <button class="btn" @click="showSlotModal = true">发评测券</button>
            <button
              class="btn btn-primary"
              :disabled="busy || activeReadyCount === 0 || isRunActive"
              @click="openTournamentConfigModal"
            >
              {{ isRunActive ? "开赛中…" : `统一开赛 (${activeReadyCount})` }}
            </button>
          </div>
        </div>

        <div v-if="visibleBenchEntries.length" class="admin-list">
          <div
            v-for="e in visibleBenchEntries"
            :key="e.id"
            class="admin-row"
            :class="{ 'admin-row--muted': e.status === 'deleted' }"
          >
            <div class="admin-row-main">
              <span class="color-dot" :style="{ background: e.accent_color }"></span>
              <div>
                <div class="admin-row-title">{{ e.label }}</div>
                <div v-if="e.model_name && !String(e.label || '').includes(e.model_name)" class="admin-row-sub">
                  {{ e.model_name }} · {{ e.harness_name }}
                </div>
              </div>
            </div>

            <div class="admin-row-status">
              <span class="status-dot" :class="`status-dot--${e.status}`"></span>
              <span>{{ entryStateText(e) }}</span>
            </div>

            <div class="admin-row-actions">
              <template v-if="e.status === 'pending_submission'">
                <button class="btn btn-sm btn-ghost" :disabled="busy" @click="reissueTicket(e)">重发券</button>
                <button class="btn btn-sm btn-ghost" :disabled="busy" @click="deleteOnly(e)">取消</button>
              </template>
              <template v-else-if="e.status === 'active'">
                <button class="btn btn-sm btn-ghost" :disabled="busy" @click="deleteAndRerunSlot(e)">重跑</button>
                <button class="btn btn-sm btn-ghost" :disabled="busy" @click="deleteOnly(e)">删除</button>
              </template>
              <span v-else class="admin-row-sub">已作废</span>
            </div>
          </div>
        </div>
        <div v-else class="empty-state">
          暂无官模基准，点击右上角「发评测券」添加模型。
        </div>

        <!-- Subtle footer toggles for deleted items & tournament history -->
        <div v-if="deletedBenchCount > 0 || recentRuns.length > 0" class="admin-foot-toggles">
          <button
            v-if="deletedBenchCount > 0"
            class="btn btn-ghost btn-sm"
            @click="showDeletedEntries = !showDeletedEntries"
          >
            {{ showDeletedEntries ? "隐藏已作废条目" : `查看已作废条目 (${deletedBenchCount})` }}
          </button>
          <button
            v-if="recentRuns.length > 0"
            class="btn btn-ghost btn-sm"
            @click="showRunHistory = !showRunHistory"
          >
            {{ showRunHistory ? "收起开赛记录" : `历史开赛记录 (${recentRuns.length})` }}
          </button>
        </div>

        <!-- Collapsible Tournament Runs History -->
        <div v-if="showRunHistory && recentRuns.length" class="admin-list" style="margin-top: 12px;">
          <div v-for="r in recentRuns" :key="r.id" class="admin-row admin-row--compact">
            <div class="admin-row-main">
              <span class="admin-row-title">{{ r.roster_size }} 位模型统一赛</span>
              <span class="admin-row-sub mono">{{ formatModeProgress(r.per_mode_progress) }}</span>
            </div>
            <div class="admin-row-status">{{ runStatusLabel(r.status) }}</div>
            <div class="admin-row-actions mono num" style="font-size: 13px; color: var(--text-muted);">
              {{ r.completed_matches }} / {{ r.total_matches }} 局
            </div>
          </div>
        </div>
      </div>

      <!-- TAB 2: Clean Arena & Rules Management -->
      <div v-if="tab === 'drafts'" class="section" style="margin-top: 32px;">
        <div v-if="visibleVersions.length" class="admin-list">
          <div v-for="v in visibleVersions" :key="v.id" class="admin-row">
            <div class="admin-row-main">
              <div>
                <div class="admin-row-title">
                  {{ v.arena_name }}
                  <span class="mono" style="margin-left: 8px; font-size: 12.5px; color: var(--text-muted); font-weight: 400;">
                    v{{ v.version_number }}
                  </span>
                </div>
              </div>
            </div>

            <div class="admin-row-status">
              <span class="status-dot" :class="`status-dot--${v.status}`"></span>
              <span>{{ versionStatusLabel(v.status) }}</span>
            </div>

            <div class="admin-row-actions">
              <button class="btn btn-sm btn-ghost" :disabled="busy" @click="openPromptEditor(v.id)">编辑规则</button>
              <button class="btn btn-sm btn-ghost" :disabled="busy" @click="validateDraft(v.id)">校验</button>
              <RouterLink v-if="v.has_sample_replay" :to="`/admin/drafts/${v.id}/preview`" class="btn btn-sm btn-ghost">
                预览
              </RouterLink>
              <button
                v-if="v.status === 'validated'"
                class="btn btn-sm btn-primary"
                :disabled="busy"
                @click="publishDraft(v.id)"
              >
                发布
              </button>
            </div>
          </div>
        </div>

        <div v-if="versions.length > latestVersions.length" class="admin-foot-toggles">
          <button class="btn btn-ghost btn-sm" @click="showAllVersions = !showAllVersions">
            {{ showAllVersions ? "仅显示当前版本" : `查看全部历史版本 (${versions.length})` }}
          </button>
        </div>
      </div>

      <!-- Modal: Universal Manifest-Driven Tournament Configurator -->
      <div v-if="showTournamentModal && tournamentSchema" class="modal-backdrop" @click.self="showTournamentModal = false">
        <div class="modal-panel" style="max-width: 740px;">
          <div class="section-head" style="margin-bottom: 16px;">
            <h2>配置统一开赛 · {{ tournamentSchema.arena_name }}</h2>
            <span class="pill mono">{{ tournamentSchema.active_roster_count }} 位已交卷模型</span>
          </div>

          <div class="tour-modes">
            <div v-for="m in tournamentSchema.modes" :key="m.key" class="tour-mode-block">
              <div class="tour-mode-head">
                <label class="checkbox-row" style="color: var(--text); font-weight: 600;">
                  <input
                    v-model="tourForm.mode_configs[m.key].enabled"
                    type="checkbox"
                    :disabled="!m.roster_ready"
                    @change="refreshTournamentPlan"
                  />
                  <span>{{ m.label }}</span>
                  <span class="pill">{{ m.player_count }} 人/局</span>
                </label>
                <span v-if="!m.roster_ready" class="pill pill--warning">
                  需至少 {{ m.min_roster_required }} 位已交卷模型
                </span>
              </div>

              <div v-if="tourForm.mode_configs[m.key]?.enabled && m.roster_ready" class="tour-mode-body">
                <!-- Dynamic Scenarios / Maps / Levels selector -->
                <div v-if="m.has_multiple_scenarios" class="field">
                  <div class="section-head" style="margin-bottom: 6px;">
                    <label>勾选{{ m.scenario_label }}（{{ tourForm.mode_configs[m.key].scenarios.length }}/{{ m.scenarios.length }}）</label>
                    <div style="display: flex; gap: 6px;">
                      <button type="button" class="btn btn-ghost btn-sm" @click="selectScenarioGroup(m, 'all')">全选</button>
                      <button
                        v-for="grp in scenarioGroups(m)"
                        :key="grp"
                        type="button"
                        class="btn btn-ghost btn-sm"
                        @click="selectScenarioGroup(m, grp)"
                      >
                        仅{{ groupLabel(grp) }}
                      </button>
                    </div>
                  </div>
                  <div class="scenario-chips">
                    <button
                      v-for="sc in m.scenarios"
                      :key="sc.key"
                      type="button"
                      class="chip-toggle"
                      :class="{ active: tourForm.mode_configs[m.key].scenarios.includes(sc.key) }"
                      @click="toggleScenario(m.key, sc.key)"
                    >
                      <span>{{ sc.label }}</span>
                    </button>
                  </div>
                </div>

                <!-- Dynamic numeric / fairness knobs (only shown when relevant to this arena!) -->
                <div class="tour-knobs">
                  <div v-if="tournamentSchema.stochasticity !== 'none'" class="field" style="width: 150px;">
                    <label>每{{ m.scenario_label }}种子数</label>
                    <select v-model.number="tourForm.mode_configs[m.key].seed_count" class="select" @change="refreshTournamentPlan">
                      <option v-for="n in [1, 2, 3, 4, 5]" :key="n" :value="n">{{ n }} 个种子</option>
                    </select>
                  </div>

                  <div v-if="m.supports_rotations" class="field" style="width: 150px;">
                    <label>座位轮换次数</label>
                    <select v-model.number="tourForm.mode_configs[m.key].rotations" class="select" @change="refreshTournamentPlan">
                      <option v-for="r in rotationOptions(m.player_count)" :key="r" :value="r">轮换 {{ r }} 次</option>
                    </select>
                  </div>

                  <div v-if="m.supports_rotations" class="field" style="width: 160px;">
                    <label>最大均衡分组数</label>
                    <select v-model.number="tourForm.mode_configs[m.key].max_pods" class="select" @change="refreshTournamentPlan">
                      <option v-for="p in [5, 10, 15, 25]" :key="p" :value="p">最多 {{ p }} 组</option>
                    </select>
                  </div>

                  <label v-if="m.supports_swap_seats" class="checkbox-row" style="margin-top: 22px;">
                    <input v-model="tourForm.mode_configs[m.key].swap_seats" type="checkbox" @change="refreshTournamentPlan" />
                    <span>双边换座消除先手/出生点偏差</span>
                  </label>
                </div>
              </div>
            </div>
          </div>

          <!-- Parallel Workers & Live Dry-Schedule Preview -->
          <div class="plan-footer">
            <div class="field" style="width: 160px;">
              <label>同时进行的对局</label>
              <select v-model.number="tourForm.workers" class="select" @change="refreshTournamentPlan">
                <option v-for="w in tournamentWorkerOptions" :key="w" :value="w">{{ w }} 路并行</option>
              </select>
            </div>

            <div v-if="tourPlan" class="plan-summary mono num">
              <div>
                预计总对局：<strong>{{ tourPlan.total_matches }}</strong> 局
                <span v-if="tourPlan.total_matches > 0"> · 约 {{ tourPlan.estimated_seconds }}s</span>
              </div>
              <div style="font-size: 12px; color: var(--text-secondary); margin-top: 4px;">
                {{
                  Object.entries(tourPlan.per_mode_counts || {})
                    .map(([k, v]) => `${k}: ${v} 局`)
                    .join(" · ") || "请勾选至少一个有效模式"
                }}
              </div>
            </div>
          </div>

          <div style="display: flex; justify-content: flex-end; gap: 8px; margin-top: 20px;">
            <button type="button" class="btn btn-ghost" @click="showTournamentModal = false">取消</button>
            <button
              type="button"
              class="btn btn-primary"
              :disabled="busy || !tourPlan || tourPlan.total_matches === 0"
              @click="launchAsyncTournament"
            >
              开始后台统一开赛（{{ tourPlan?.total_matches || 0 }} 局）
            </button>
          </div>
        </div>
      </div>

      <!-- Modal 1: Pre-create Benchmark Slot & Issue Single-use Ticket -->
      <div v-if="showSlotModal" class="modal-backdrop" @click.self="showSlotModal = false">
        <div class="modal-panel" style="max-width: 560px;">
          <h2 style="margin-bottom: 16px;">创建基准评测任务（{{ selectedArena }}）</h2>
          <form class="form-stack" @submit.prevent="createBenchmarkSlot">
            <div class="two-col">
              <div class="field">
                <label>模型型号（由管理员锁定）</label>
                <input v-model="slotForm.model_name" class="input" placeholder="如 Gemini Argon" required />
              </div>
              <div class="field">
                <label>Harness（由管理员锁定）</label>
                <input v-model="slotForm.harness_name" class="input" placeholder="如 Antigravity / Claude Code" required />
              </div>
            </div>
            <div class="two-col">
              <div class="field">
                <label>榜单显示标签（可选）</label>
                <input v-model="slotForm.label" class="input" placeholder="留空自动组合" />
              </div>
              <div class="field">
                <label>Prompt 版本</label>
                <input v-model="slotForm.prompt_version" class="input" placeholder="std-v1" />
              </div>
            </div>
            <div class="field">
              <label>预设体素外观</label>
              <select v-model="slotForm.voxel_slug" class="select">
                <option v-for="v in voxels" :key="v.slug" :value="v.slug">
                  {{ v.name }} ({{ v.is_builtin ? "内置" : "自建" }})
                </option>
              </select>
            </div>
            <label class="checkbox-row">
              <input v-model="slotForm.allow_custom_voxel" type="checkbox" />
              <span>允许被测 AI 在提交时附带自建体素 JSON</span>
            </label>
            <div style="display: flex; gap: 8px; margin-top: 8px;">
              <button type="submit" class="btn btn-primary" :disabled="busy">
                {{ busy ? "生成中…" : "生成一次性评测券与提示词" }}
              </button>
              <button type="button" class="btn btn-ghost" @click="showSlotModal = false">取消</button>
            </div>
          </form>
        </div>
      </div>

      <!-- Modal 2: Issued Ticket & Copyable Prompt -->
      <div v-if="issuedTicketModal" class="modal-backdrop" @click.self="issuedTicketModal = null">
        <div class="modal-panel" style="max-width: 680px;">
          <div class="section-head" style="margin-bottom: 16px;">
            <h2>评测券已生成 · {{ issuedTicketModal.entry.label }}</h2>
            <span class="pill pill--warning">仅显示一次</span>
          </div>

          <div class="field" style="margin-bottom: 16px;">
            <label>一次性评测券 Token（严格限定仅可试跑与向此槽位提交 1 次）</label>
            <div style="display: flex; gap: 8px;">
              <input :value="issuedTicketModal.ticket_token" class="input mono" readonly />
              <button class="btn" @click="copyToClipboard(issuedTicketModal.ticket_token, 'tok')">
                {{ copiedKey === "tok" ? "已复制" : "复制" }}
              </button>
            </div>
          </div>

          <div class="field">
            <div class="section-head" style="margin-bottom: 8px;">
              <label>直接发给目标 Harness + AI 的完整指令</label>
              <button class="btn btn-primary btn-sm" @click="copyToClipboard(issuedTicketModal.prompt, 'prompt')">
                {{ copiedKey === "prompt" ? "已复制提示词" : "一键复制提示词" }}
              </button>
            </div>
            <pre class="code-block" style="white-space: pre-wrap; max-height: 320px;">{{ issuedTicketModal.prompt }}</pre>
          </div>

          <div style="display: flex; justify-content: flex-end; margin-top: 20px;">
            <button class="btn" @click="issuedTicketModal = null">关闭</button>
          </div>
        </div>
      </div>

      <!-- Modal 3: Direct Manual Code Benchmark Submission -->
      <div v-if="showManualModal" class="modal-backdrop" @click.self="showManualModal = false">
        <div class="modal-panel" style="max-width: 600px;">
          <h2 style="margin-bottom: 16px;">手动粘贴代码交卷（{{ selectedArena }}）</h2>
          <form class="form-stack" @submit.prevent="submitManualBenchmark">
            <div class="two-col">
              <div class="field">
                <label>模型型号</label>
                <input v-model="benchForm.model_name" class="input" placeholder="如 Gemini Argon" required />
              </div>
              <div class="field">
                <label>Harness</label>
                <input v-model="benchForm.harness_name" class="input" placeholder="如 Antigravity" required />
              </div>
            </div>
            <div class="two-col">
              <div class="field">
                <label>显示标签</label>
                <input v-model="benchForm.label" class="input" placeholder="留空自动组合" />
              </div>
              <div class="field">
                <label>体素小人</label>
                <select v-model="benchForm.voxel_slug" class="select">
                  <option v-for="v in voxels" :key="v.slug" :value="v.slug">{{ v.name }}</option>
                </select>
              </div>
            </div>
            <div class="field">
              <label>单文件 Python 作答代码</label>
              <textarea v-model="benchForm.code" class="textarea" required></textarea>
            </div>
            <div style="display: flex; gap: 8px; margin-top: 8px;">
              <button type="submit" class="btn btn-primary" :disabled="busy">
                {{ busy ? "校验并保存中…" : "保存交卷（待统一开赛）" }}
              </button>
              <button type="button" class="btn btn-ghost" @click="showManualModal = false">取消</button>
            </div>
          </form>
        </div>
      </div>

      <!-- Modal 4: Edit Arena Rules Prompt (brief_md / summary / starter_code) -->
      <div v-if="promptModal" class="modal-backdrop" @click.self="promptModal = null">
        <div class="modal-panel" style="max-width: 780px;">
          <div class="section-head" style="margin-bottom: 16px;">
            <h2>编辑规则提示词 · {{ promptModal.arena_name }} (v{{ promptModal.version_number }})</h2>
            <span class="pill mono">/api/v1/arenas/{{ promptModal.arena_slug }}/brief</span>
          </div>

          <form class="form-stack" @submit.prevent="savePromptEdits">
            <div class="field">
              <label>大厅简介（summary）</label>
              <input v-model="promptModal.summary" class="input" maxlength="240" />
            </div>

            <div class="field">
              <div class="section-head" style="margin-bottom: 4px;">
                <label>竞技场规则提示词（brief_md · 外部 AI 读取的完整规则）</label>
                <span class="mono" style="font-size: 12px; color: var(--text-secondary);">
                  {{ promptModal.brief_md.length }} 字符
                </span>
              </div>
              <textarea v-model="promptModal.brief_md" class="textarea" style="min-height: 300px;" required></textarea>
            </div>

            <div>
              <button type="button" class="btn btn-ghost btn-sm" @click="showStarterInModal = !showStarterInModal">
                {{ showStarterInModal ? "收起初始模板代码 (starter_code)" : "同时编辑初始模板代码 (starter_code)" }}
              </button>
            </div>

            <div v-if="showStarterInModal" class="field">
              <label>初始模板代码（starter_code · 保存时会自动做安全语法检查）</label>
              <textarea v-model="promptModal.starter_code" class="textarea" style="min-height: 220px;"></textarea>
            </div>

            <div style="display: flex; gap: 8px; margin-top: 8px;">
              <button type="submit" class="btn btn-primary" :disabled="busy">
                {{ busy ? "保存中…" : "保存并立即生效" }}
              </button>
              <button type="button" class="btn btn-ghost" @click="promptModal = null">取消</button>
            </div>
          </form>
        </div>
      </div>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useRoute } from "vue-router";
import { apiRequest, authState } from "../lib/api";

const tab = ref<"benchmarks" | "drafts">("benchmarks");
const arenas = ref<any[]>([]);
const voxels = ref<any[]>([]);
const route = useRoute();
const selectedArena = ref(typeof route.query.arena === "string" ? route.query.arena : "boomerang");
const benchEntries = ref<any[]>([]);
const versions = ref<any[]>([]);

// Dynamic Tournament Schema, Planner & Live Async Run
const tournamentSchema = ref<any>(null);
const tournamentWorkerOptions = computed(() =>
  Array.from({ length: tournamentSchema.value?.max_workers ?? 6 }, (_, index) => index + 1)
);
const recentRuns = ref<any[]>([]);
const activeRun = ref<any>(null);
const showTournamentModal = ref(false);
const tourForm = ref<{ mode_configs: Record<string, any>; workers: number }>({
  mode_configs: {},
  workers: 4,
});
const tourPlan = ref<any>(null);
let pollTimer: number | null = null;

const busy = ref(false);
const notice = ref("");
const errMsg = ref("");
const showSlotModal = ref(false);
const showManualModal = ref(false);
const issuedTicketModal = ref<{ entry: any; ticket_token: string; prompt: string } | null>(null);
const promptModal = ref<any>(null);
const showStarterInModal = ref(false);
const copiedKey = ref("");

const activeReadyCount = computed(() => benchEntries.value.filter((e) => e.status === "active").length);
const deletedBenchCount = computed(() => benchEntries.value.filter((e) => e.status === "deleted").length);
const showDeletedEntries = ref(false);
const showRunHistory = ref(false);
const showAllVersions = ref(false);

const visibleBenchEntries = computed(() =>
  showDeletedEntries.value ? benchEntries.value : benchEntries.value.filter((e) => e.status !== "deleted")
);

const latestVersions = computed(() => {
  const maxPublished = new Map<string, number>();
  for (const v of versions.value) {
    if (v.status === "published") {
      const prev = maxPublished.get(v.arena_slug) ?? -1;
      if (v.version_number > prev) maxPublished.set(v.arena_slug, v.version_number);
    }
  }
  const seen = new Set<string>();
  const out: any[] = [];
  for (const v of versions.value) {
    const pubVer = maxPublished.get(v.arena_slug) ?? -1;
    // Show pending drafts strictly newer than the live published version
    if ((v.status === "validated" || v.status === "draft") && v.version_number > pubVer) {
      out.push(v);
      continue;
    }
    if (!seen.has(v.arena_slug) && (pubVer === -1 || v.version_number === pubVer)) {
      seen.add(v.arena_slug);
      out.push(v);
    }
  }
  return out;
});

const visibleVersions = computed(() => (showAllVersions.value ? versions.value : latestVersions.value));

const isRunActive = computed(
  () => activeRun.value && (activeRun.value.status === "pending" || activeRun.value.status === "running")
);

function entryStateText(e: any) {
  if (e.status === "pending_submission") return "待交卷";
  if (e.status === "deleted") return "已作废";
  if (e.suite_progress?.status === "completed") return `已完赛 ${e.suite_progress.completed} 局`;
  return "已交卷 · 待开赛";
}

function runStatusLabel(st: string) {
  if (st === "completed") return "已完成";
  if (st === "running") return "进行中";
  if (st === "cancelled") return "已取消";
  if (st === "failed") return "失败";
  return st;
}

function versionStatusLabel(st: string) {
  if (st === "published") return "已上线";
  if (st === "validated") return "待发布";
  if (st === "draft") return "草稿";
  if (st === "failed") return "校验失败";
  return st;
}

const slotForm = ref({
  model_name: "",
  harness_name: "Antigravity",
  label: "",
  prompt_version: "std-v1",
  voxel_slug: "gemini",
  allow_custom_voxel: false,
});

const benchForm = ref({
  model_name: "",
  harness_name: "",
  label: "",
  voxel_slug: "gemini",
  code: "",
});

function statusLabel(st: string) {
  if (st === "active") return "生效中";
  if (st === "pending_submission") return "待 AI 提交";
  if (st === "deleted") return "已删除重跑";
  return st;
}

function summarizeChecks(rep: any) {
  if (!rep || !Array.isArray(rep.checks)) return "尚未验证";
  const ok = rep.checks.filter((c: any) => c.ok).length;
  return `${ok}/${rep.checks.length} 项通过`;
}

function formatModeProgress(pm: any) {
  if (!pm || typeof pm !== "object") return "—";
  return Object.entries(pm)
    .map(([k, v]: [string, any]) => `${k} ${v.completed}/${v.total}`)
    .join(" · ");
}

function scenarioGroups(m: any): string[] {
  const gs = new Set<string>();
  for (const s of m.scenarios || []) {
    if (s.group && s.group !== "default") gs.add(s.group);
  }
  return Array.from(gs);
}

function groupLabel(g: string) {
  if (g === "public") return "公开";
  if (g === "hidden") return "隐藏";
  return g;
}

function rotationOptions(pc: number) {
  const opts = [];
  for (let i = 1; i <= Math.min(pc, 4); i++) opts.push(i);
  return opts;
}

async function copyToClipboard(text: string, key: string) {
  await navigator.clipboard?.writeText(text);
  copiedKey.value = key;
  setTimeout(() => {
    if (copiedKey.value === key) copiedKey.value = "";
  }, 1500);
}

function stopPolling() {
  if (pollTimer !== null) {
    window.clearInterval(pollTimer);
    pollTimer = null;
  }
}

function startPolling(runId: number) {
  stopPolling();
  pollTimer = window.setInterval(async () => {
    try {
      const res = await apiRequest(`/api/v1/admin/tournaments/${runId}`);
      activeRun.value = res.run;
      if (res.run.status !== "pending" && res.run.status !== "running") {
        stopPolling();
        if (res.run.status === "completed") {
          notice.value = `统一开赛 #${res.run.id} 已完成（共 ${res.run.completed_matches} 局），管理员榜已更新。`;
        } else if (res.run.status === "cancelled") {
          notice.value = `统一开赛 #${res.run.id} 已取消，原有管理员榜未受任何影响。`;
        } else if (res.run.status === "failed") {
          errMsg.value = `开赛失败：${res.run.error_message || "未知错误"}`;
        }
        await loadBenchmarks();
      }
    } catch {
      stopPolling();
    }
  }, 750);
}

async function loadBenchmarks() {
  if (!selectedArena.value) return;
  const [bRes, tRes] = await Promise.all([
    apiRequest(`/api/v1/arenas/${selectedArena.value}/benchmarks?include_deleted=1`),
    apiRequest(`/api/v1/admin/arenas/${selectedArena.value}/benchmarks/tournament-schema`),
  ]);
  benchEntries.value = bRes.entries || [];
  tournamentSchema.value = tRes.schema;
  recentRuns.value = tRes.recent_runs || [];
  activeRun.value = tRes.active_run || null;
  if (activeRun.value && (activeRun.value.status === "pending" || activeRun.value.status === "running")) {
    startPolling(activeRun.value.id);
  } else {
    stopPolling();
  }
}

async function onArenaChanged() {
  stopPolling();
  await loadBenchmarks();
  const st = await apiRequest(`/api/v1/arenas/${selectedArena.value}/starter`);
  benchForm.value.code = st.starter_code || "";
}

async function openTournamentConfigModal() {
  errMsg.value = "";
  await loadBenchmarks();
  if (!tournamentSchema.value) return;
  const modeConfigs: Record<string, any> = {};
  for (const m of tournamentSchema.value.modes || []) {
    modeConfigs[m.key] = {
      enabled: Boolean(m.defaults.enabled),
      scenarios: [...(m.defaults.scenarios || [])],
      seed_count: Math.max(1, (m.defaults.seeds || [101]).length),
      swap_seats: Boolean(m.defaults.swap_seats),
      rotations: m.defaults.rotations || 1,
      max_pods: m.defaults.max_pods || 15,
    };
  }
  tourForm.value = {
    mode_configs: modeConfigs,
    workers: tournamentSchema.value.recommended_workers || 4,
  };
  showTournamentModal.value = true;
  await refreshTournamentPlan();
}

function toggleScenario(mkey: string, scKey: string) {
  const list: string[] = tourForm.value.mode_configs[mkey].scenarios;
  const idx = list.indexOf(scKey);
  if (idx >= 0) list.splice(idx, 1);
  else list.push(scKey);
  refreshTournamentPlan();
}

function selectScenarioGroup(m: any, grp: string) {
  if (grp === "all") {
    tourForm.value.mode_configs[m.key].scenarios = m.scenarios.map((s: any) => s.key);
  } else {
    tourForm.value.mode_configs[m.key].scenarios = m.scenarios.filter((s: any) => s.group === grp).map((s: any) => s.key);
  }
  refreshTournamentPlan();
}

async function refreshTournamentPlan() {
  try {
    tourPlan.value = await apiRequest(`/api/v1/admin/arenas/${selectedArena.value}/benchmarks/plan`, {
      method: "POST",
      body: tourForm.value,
    });
  } catch (err: any) {
    tourPlan.value = null;
    errMsg.value = err.message;
  }
}

async function launchAsyncTournament() {
  notice.value = "";
  errMsg.value = "";
  busy.value = true;
  try {
    const res = await apiRequest(`/api/v1/admin/arenas/${selectedArena.value}/benchmarks/run-tournament`, {
      method: "POST",
      body: { ...tourForm.value, sync: false },
    });
    showTournamentModal.value = false;
    activeRun.value = res.run;
    startPolling(res.run.id);
  } catch (err: any) {
    errMsg.value = err.message;
  } finally {
    busy.value = false;
  }
}

async function cancelActiveRun() {
  if (!activeRun.value) return;
  try {
    const res = await apiRequest(`/api/v1/admin/tournaments/${activeRun.value.id}/cancel`, { method: "POST" });
    activeRun.value = res.run;
  } catch (err: any) {
    errMsg.value = err.message;
  }
}

async function loadAll() {
  if (!authState.user?.is_admin) return;
  const [aRes, dRes, vRes] = await Promise.all([
    apiRequest("/api/v1/arenas"),
    apiRequest("/api/v1/admin/arenas/drafts"),
    apiRequest("/api/v1/voxels"),
  ]);
  arenas.value = aRes.arenas || [];
  versions.value = dRes.versions || [];
  voxels.value = vRes.voxels || [];
  if (arenas.value.length && !arenas.value.some(a => a.slug === selectedArena.value)) {
    selectedArena.value = arenas.value[0].slug;
  }
  await loadBenchmarks();
  if (!benchForm.value.code && selectedArena.value) {
    const st = await apiRequest(`/api/v1/arenas/${selectedArena.value}/starter`);
    benchForm.value.code = st.starter_code || "";
  }
}

async function createBenchmarkSlot() {
  notice.value = "";
  errMsg.value = "";
  busy.value = true;
  try {
    const res = await apiRequest(`/api/v1/admin/arenas/${selectedArena.value}/benchmark-slots`, {
      method: "POST",
      body: slotForm.value,
    });
    showSlotModal.value = false;
    issuedTicketModal.value = {
      entry: res.entry,
      ticket_token: res.ticket_token,
      prompt: res.prompt,
    };
    slotForm.value.model_name = "";
    slotForm.value.label = "";
    await loadBenchmarks();
  } catch (err: any) {
    errMsg.value = err.message;
  } finally {
    busy.value = false;
  }
}

async function reissueTicket(e: any) {
  notice.value = "";
  errMsg.value = "";
  busy.value = true;
  try {
    const res = await apiRequest(`/api/v1/admin/benchmarks/${e.id}/reissue-ticket`, { method: "POST" });
    issuedTicketModal.value = {
      entry: res.entry,
      ticket_token: res.ticket_token,
      prompt: res.prompt,
    };
    await loadBenchmarks();
  } catch (err: any) {
    errMsg.value = err.message;
  } finally {
    busy.value = false;
  }
}

async function deleteAndRerunSlot(e: any) {
  notice.value = "";
  errMsg.value = "";
  busy.value = true;
  try {
    const res = await apiRequest(`/api/v1/admin/benchmarks/${e.id}/delete-and-rerun-slot`, {
      method: "POST",
      body: { reason: "Admin deleted and issued rerun slot" },
    });
    notice.value = `已删除「${e.label}」（排除 ${res.deleted.excluded_matches} 局并重算管理员榜），并生成新的重跑评测券。`;
    issuedTicketModal.value = {
      entry: res.entry,
      ticket_token: res.ticket_token,
      prompt: res.prompt,
    };
    await loadBenchmarks();
  } catch (err: any) {
    errMsg.value = err.message;
  } finally {
    busy.value = false;
  }
}

async function deleteOnly(e: any) {
  notice.value = "";
  errMsg.value = "";
  busy.value = true;
  try {
    const res = await apiRequest(`/api/v1/admin/benchmarks/${e.id}`, {
      method: "DELETE",
      body: { reason: "Deleted by admin" },
    });
    notice.value = `已删除「${e.label}」，排除 ${res.excluded_matches} 局历史基准对局并无污染重算管理员榜。`;
    await loadBenchmarks();
  } catch (err: any) {
    errMsg.value = err.message;
  } finally {
    busy.value = false;
  }
}

async function submitManualBenchmark() {
  notice.value = "";
  errMsg.value = "";
  busy.value = true;
  try {
    const res = await apiRequest(`/api/v1/admin/arenas/${selectedArena.value}/benchmarks`, {
      method: "POST",
      body: benchForm.value,
    });
    showManualModal.value = false;
    notice.value = `「${res.entry.label}」已保存交卷，等全部模型就绪后点击「配置并统一开赛」即可重比一整轮。`;
    await loadBenchmarks();
  } catch (err: any) {
    errMsg.value = err.message;
  } finally {
    busy.value = false;
  }
}

async function validateDraft(versionId: number) {
  notice.value = "";
  errMsg.value = "";
  busy.value = true;
  try {
    const res = await apiRequest(`/api/v1/admin/arenas/drafts/${versionId}/validate`, { method: "POST" });
    notice.value = res.passed ? "门禁全部通过！可点击「3D 预览」查看效果后审批发布。" : "门禁未通过，请检查错误详情。";
    await loadAll();
  } catch (err: any) {
    errMsg.value = err.message;
    await loadAll();
  } finally {
    busy.value = false;
  }
}

async function openPromptEditor(versionId: number) {
  notice.value = "";
  errMsg.value = "";
  showStarterInModal.value = false;
  try {
    promptModal.value = await apiRequest(`/api/v1/admin/arenas/versions/${versionId}/prompt`);
  } catch (err: any) {
    errMsg.value = err.message;
  }
}

async function savePromptEdits() {
  if (!promptModal.value) return;
  notice.value = "";
  errMsg.value = "";
  busy.value = true;
  try {
    const body: any = {
      summary: promptModal.value.summary,
      brief_md: promptModal.value.brief_md,
    };
    if (showStarterInModal.value) {
      body.starter_code = promptModal.value.starter_code;
    }
    await apiRequest(`/api/v1/admin/arenas/versions/${promptModal.value.version_id}/prompt`, {
      method: "PATCH",
      body,
    });
    notice.value = `「${promptModal.value.arena_name}」规则提示词已保存，外部 AI 立即读取最新版本。`;
    promptModal.value = null;
    await loadAll();
  } catch (err: any) {
    errMsg.value = err.message;
  } finally {
    busy.value = false;
  }
}

async function publishDraft(versionId: number) {
  notice.value = "";
  errMsg.value = "";
  busy.value = true;
  try {
    await apiRequest(`/api/v1/admin/arenas/drafts/${versionId}/publish`, { method: "POST" });
    notice.value = "竞技场已发布上线！";
    await loadAll();
  } catch (err: any) {
    errMsg.value = err.message;
  } finally {
    busy.value = false;
  }
}

watch(() => authState.user, loadAll);
onMounted(loadAll);
onBeforeUnmount(stopPolling);
</script>

<style scoped>
.form-stack {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.two-col {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}

.checkbox-row {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  color: var(--text-secondary);
  cursor: pointer;
}

.progress-panel {
  margin-top: 24px;
  padding: 20px;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
}

.progress-track {
  width: 100%;
  height: 8px;
  background: #e4e4ea;
  border-radius: var(--radius-pill);
  overflow: hidden;
}

.progress-fill {
  height: 100%;
  background: var(--accent);
  transition: width 250ms ease-out;
}

.progress-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  margin-top: 10px;
  font-size: 12px;
  color: var(--text-secondary);
}

.tour-modes {
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.tour-mode-block {
  padding-bottom: 20px;
  border-bottom: 1px solid var(--hairline);
}

.tour-mode-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.tour-mode-body {
  margin-top: 14px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.scenario-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.chip-toggle {
  display: inline-flex;
  align-items: center;
  height: 30px;
  padding: 0 12px;
  border-radius: var(--radius-pill);
  border: 1px solid var(--border);
  background: var(--bg);
  font-size: 12.5px;
  color: var(--text-secondary);
  cursor: pointer;
  transition: background-color 150ms ease-out, border-color 150ms ease-out, color 150ms ease-out;
}

.chip-toggle:hover {
  background: var(--surface);
  color: var(--text);
}

.chip-toggle.active {
  background: var(--accent-tint);
  border-color: var(--accent);
  color: var(--accent);
  font-weight: 500;
}

.tour-knobs {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 16px;
}

.plan-footer {
  margin-top: 20px;
  padding-top: 16px;
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 16px;
}

.plan-summary {
  text-align: right;
  font-size: 14px;
  color: var(--text);
}

.admin-list {
  display: flex;
  flex-direction: column;
  border-top: 1px solid var(--hairline);
}

.admin-row {
  display: grid;
  grid-template-columns: minmax(0, 1.5fr) 180px auto;
  align-items: center;
  gap: 20px;
  padding: 18px 16px;
  border-bottom: 1px solid var(--hairline);
  border-radius: 14px;
  transition: background-color 150ms ease-out;
}

.admin-row:hover {
  background: var(--surface);
}

.admin-row--compact {
  padding: 14px 16px;
}

.admin-row--muted {
  opacity: 0.45;
}

.admin-row-main {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
}

.admin-row-title {
  font-size: 15px;
  font-weight: 500;
  color: var(--text);
}

.admin-row-sub {
  font-size: 12.5px;
  color: var(--text-muted);
  margin-top: 2px;
}

.admin-row-status {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 13.5px;
  color: var(--text-secondary);
  white-space: nowrap;
}

.status-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--text-muted);
  flex-shrink: 0;
}

.status-dot--active,
.status-dot--published {
  background: var(--success);
}

.status-dot--pending_submission,
.status-dot--draft {
  background: var(--warning);
}

.status-dot--validated {
  background: var(--accent);
}

.status-dot--failed,
.status-dot--deleted {
  background: var(--danger);
}

.admin-row-actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 4px;
  white-space: nowrap;
}

.admin-foot-toggles {
  margin-top: 16px;
  display: flex;
  align-items: center;
  gap: 8px;
}

@media (max-width: 768px) {
  .admin-row {
    grid-template-columns: 1fr;
    gap: 10px;
  }
  .admin-row-actions {
    justify-content: flex-start;
  }
}
</style>
