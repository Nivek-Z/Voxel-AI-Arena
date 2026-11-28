<template>
  <div class="page-shell">
    <div v-if="!arena" class="empty-state">加载中…</div>
    <template v-else>
      <div class="section-head">
        <div>
          <RouterLink to="/" class="back-link">← 返回竞技场</RouterLink>
          <h1 style="margin-top: 10px;">{{ arena.name }}</h1>
          <div class="arena-meta-line">
            <span class="mono">v{{ arena.version_number }}</span>
            <span>·</span>
            <span>{{ formatSubmissionBadge(arena.submission_format) }}</span>
            <template v-if="arena.has_native_engine">
              <span>·</span>
              <span>Native C++ 引擎</span>
            </template>
            <template v-if="arena.avatar_mode === 'none'">
              <span>·</span>
              <span>工程仿真赛场</span>
            </template>
          </div>
        </div>

        <div class="segmented">
          <button :class="{ active: track === 'player' }" @click="switchTrack('player')">玩家榜</button>
          <button :class="{ active: track === 'admin' }" @click="switchTrack('admin')">管理员榜</button>
        </div>
      </div>

      <div class="tabs" style="margin-top: 24px;">
        <button :class="{ active: mainTab === 'leaderboard' }" @click="mainTab = 'leaderboard'">排行榜与评测</button>
        <button :class="{ active: mainTab === 'matches' }" @click="mainTab = 'matches'; loadFilteredMatches()">对局与组合回放</button>
        <button :class="{ active: mainTab === 'brief' }" @click="loadBrief(); mainTab = 'brief'">规则与接入协议</button>
      </div>

      <!-- TAB 1: Dynamic Leaderboard + Player Anchor Evaluation + Combo Replay Jump -->
      <div v-if="mainTab === 'leaderboard'" class="section" style="margin-top: 28px;">
        <div v-if="actionError" class="banner banner--error">{{ actionError }}</div>
        <div v-if="actionNotice" class="banner banner--success">{{ actionNotice }}</div>

        <!-- Inline Player Evaluation Action Bar (replaces random matchmaking) -->
        <div v-if="authState.user" class="action-strip">
          <select v-model="selectedCharSlug" class="select" style="width: 210px;" @change="loadEvalPlan">
            <option value="" disabled>选择我的 AI 角色</option>
            <option v-for="c in mySubmittedChars" :key="c.slug" :value="c.slug">
              {{ c.name }} (v{{ activeSubVersionFor(c) }})
            </option>
          </select>

          <button
            class="btn btn-primary"
            :disabled="!selectedCharSlug || evalStarting || isEvalRunning"
            @click="startPlayerEval"
          >
            {{
              isEvalRunning
                ? "评测运行中…"
                : evalStarting
                  ? "启动中…"
                  : isSoloArena
                    ? "运行全关卡评测（更新玩家榜）"
                    : "对标官模评测（更新玩家榜）"
            }}
          </button>

          <span v-if="evalPlan && !isEvalRunning" class="plan-hint mono num">
            <template v-if="evalPlan.total_matches > 0">
              共 {{ evalPlan.total_matches }} 局<template v-if="!isSoloArena"> · 对标 {{ evalPlan.anchor_count }} 个官模</template> · 约 {{ evalPlan.estimated_seconds }}s（覆盖旧分）
            </template>
            <template v-else>
              {{ Object.values(evalPlan.skipped_modes || {}).join("；") || "暂无可评测模式" }}
            </template>
          </span>

          <!-- Optional unranked 1-match practice vs a chosen official model (PvP only) -->
          <template v-if="!isSoloArena && benchmarks.length && mySubmittedChars.length">
            <div class="practice-group">
              <select v-model="practiceMode" class="select" style="width: 120px;">
                <option v-for="m in arena.modes" :key="m.key" :value="m.key">{{ m.label }}</option>
              </select>
              <select v-model="selectedBenchmarkId" class="select" style="width: 190px;">
                <option v-for="b in benchmarks" :key="b.id" :value="b.id">
                  官模：{{ b.label }}
                </option>
              </select>
              <button
                class="btn btn-sm"
                :disabled="!selectedCharSlug || !selectedBenchmarkId || practiceBusy"
                @click="triggerChallengeOfficial"
              >
                {{ practiceBusy ? "切磋中…" : "单局切磋（不计分）" }}
              </button>
            </div>
          </template>

          <RouterLink v-if="!mySubmittedChars.length" to="/studio" class="btn btn-ghost btn-sm">
            去角色工坊提交 Bot →
          </RouterLink>
        </div>

        <!-- Live Async Player Evaluation Progress Bar -->
        <div v-if="activeEvalRun" class="eval-progress-panel">
          <div class="eval-progress-head">
            <div style="display: flex; align-items: center; gap: 10px; flex-wrap: wrap;">
              <span style="font-weight: 600;">
                {{ activeEvalRun.character_name }} (v{{ activeEvalRun.submission_version }})
              </span>
              <span class="pill" :class="evalStatusPill(activeEvalRun.status)">
                {{ evalStatusText(activeEvalRun.status) }}
              </span>
              <span class="mono num" style="font-size: 13px; color: var(--text-secondary);">
                {{ activeEvalRun.completed_matches }} / {{ activeEvalRun.total_matches }} 局 ({{ activeEvalRun.progress_pct }}%)
              </span>
            </div>
            <div style="display: flex; align-items: center; gap: 8px;">
              <button
                v-if="activeEvalRun.status === 'pending' || activeEvalRun.status === 'running'"
                class="btn btn-sm btn-danger"
                @click="cancelPlayerEval"
              >
                取消评测
              </button>
              <button v-else class="btn btn-ghost btn-sm" @click="activeEvalRun = null">收起</button>
            </div>
          </div>

          <div class="progress-track">
            <div
              class="progress-fill"
              :class="{ 'progress-fill--done': activeEvalRun.status === 'completed', 'progress-fill--err': activeEvalRun.status === 'failed' }"
              :style="{ width: `${activeEvalRun.progress_pct}%` }"
            ></div>
          </div>

          <div class="eval-progress-foot">
            <span style="font-size: 12.5px; color: var(--text-secondary);">
              {{ activeEvalRun.current_label || activeEvalRun.error_message || "运行中…" }}
            </span>
            <div class="pill-row">
              <span
                v-for="(prog, mkey) in activeEvalRun.per_mode_progress || {}"
                :key="mkey"
                class="pill mono num"
              >
                {{ mkey }}: {{ prog.completed }}/{{ prog.total }}
              </span>
            </div>
          </div>
        </div>

        <!-- Mode Switch + Rating Meta -->
        <div class="mode-bar">
          <div class="segmented">
            <button
              v-for="m in leaderboard.available_modes || []"
              :key="m.key"
              :class="{ active: modeKey === m.key }"
              @click="switchMode(m.key)"
            >
              {{ m.label }}
            </button>
          </div>
          <div class="lb-meta mono num">
            算法：{{ leaderboard.rating_engine }}
            <template v-if="lbSchema.higher_is_better === false"> · 越低越优</template>
            · 有效样本 {{ leaderboard.match_count }} 局
          </div>
        </div>

        <div class="filter-bar">
          <input
            v-model="lbSearch"
            class="input"
            style="width: 240px;"
            :placeholder="track === 'admin' ? '搜索模型 / Harness / 标签…' : '搜索玩家角色 / 作者 / 模型…'"
          />

          <select v-if="track === 'admin'" v-model="lbCategory" class="select" style="width: 180px;">
            <option value="">全部 Harness</option>
            <option v-for="h in harnessOptions" :key="h" :value="h">{{ h }}</option>
          </select>

          <select v-else v-model="lbCategory" class="select" style="width: 190px;">
            <option value="">全部玩家角色</option>
            <option value="public">仅看公开模型玩家</option>
            <option value="hidden">仅看隐藏模型玩家</option>
          </select>

          <span v-if="track === 'player'" class="plan-hint" style="margin-left: 4px;">
            玩家仅与官方模型对标并独立重排（玩家间不互打，点击任意玩家可查看本轮官模重排分数）
          </span>

          <div v-if="selectedCompareItems.length" class="combo-pill-bar">
            <span class="pill pill--accent">已选 {{ selectedCompareItems.length }} 位</span>
            <button class="btn btn-primary btn-sm" @click="jumpToComboReplays">
              查同场组合回放 →
            </button>
            <button class="btn btn-ghost btn-sm" @click="selectedCompareItems = []">清空</button>
          </div>
        </div>

        <table v-if="filteredLeaderboardRows.length" class="data-table">
          <thead>
            <tr>
              <th style="width: 40px;"></th>
              <th style="width: 72px;">排名</th>
              <th>{{ track === "admin" ? "模型 + Harness" : "玩家角色" }}</th>
              <th>{{ track === "admin" ? "Prompt / 哈希" : "版本 / 模型信息" }}</th>
              <th class="right">
                {{ lbSchema.primary_label || "实力分" }}<template v-if="lbSchema.primary_unit"> ({{ lbSchema.primary_unit }})</template>
              </th>
              <th v-if="track === 'player'" class="right">模拟入赛排位</th>
              <th v-if="lbSchema.show_ci" class="right">95% 区间</th>
              <th class="right">{{ lbSchema.matches_label || "对局" }}</th>
              <th v-if="lbSchema.show_win_rate" class="right">胜率</th>
              <th v-if="lbSchema.show_avg_score" class="right">均分</th>
              <th v-for="col in lbSchema.extra_columns || []" :key="col.key" class="right">
                {{ col.label }}<template v-if="col.unit"> ({{ col.unit }})</template>
              </th>
              <th class="right">{{ track === "player" ? "详情 / 回放" : "回放" }}</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="row in filteredLeaderboardRows"
              :key="row.row_key || `${row.entity_type}-${row.entity_id}`"
              :class="{ 'row-reference': row.is_reference, clickable: track === 'player' && row.matches > 0 }"
              @click="track === 'player' && row.matches > 0 && openShadowModal(row)"
            >
              <td @click.stop>
                <input
                  type="checkbox"
                  :checked="isCompareSelected(row)"
                  @change="toggleCompare(row)"
                  title="勾选选手查找回放"
                />
              </td>
              <td class="mono num">
                <div style="font-weight: 600;">{{ row.matches > 0 ? `#${row.rank}` : "—" }}</div>
              </td>
              <td>
                <div class="entity-cell">
                  <span class="color-dot" :style="{ background: row.accent_color || '#0F62FE' }"></span>
                  <div>
                    <div style="display: flex; align-items: center; gap: 6px; flex-wrap: wrap;">
                      <span style="font-weight: 600;">{{ row.name }}</span>
                      <span v-if="row.matches === 0" class="pill">待评测</span>
                    </div>
                    <div class="sub-line">
                      <template v-if="track === 'admin'">
                        {{ row.model_name }} · {{ row.harness_name }}
                      </template>
                      <template v-else>
                        @{{ row.owner_username }} · {{ row.voxel_slug }}
                      </template>
                    </div>
                  </div>
                </div>
              </td>
              <td>
                <template v-if="track === 'admin'">
                  <span class="mono" style="font-size: 12px; color: var(--text-secondary);">
                    {{ row.prompt_version }} · {{ row.code_hash }}
                  </span>
                </template>
                <template v-else>
                  <div style="display: flex; align-items: center; gap: 6px; flex-wrap: wrap;">
                    <span v-if="row.submission_version" class="pill mono">v{{ row.submission_version }}</span>
                    <span v-if="row.is_model_public" style="font-size: 13px; color: var(--text-secondary);">
                      {{ row.model_name }} / {{ row.harness_name }}
                    </span>
                    <span v-else class="pill">未公开</span>
                  </div>
                </template>
              </td>
              <td class="right mono num" style="font-weight: 600; font-size: 15px;">
                {{ row.matches > 0 ? `${row.rating}${lbSchema.primary_unit || ""}` : "—" }}
              </td>
              <td v-if="track === 'player'" class="right">
                <template v-if="row.matches > 0 && row.shadow_rank">
                  <span class="pill pill--accent mono num">
                    #{{ row.shadow_rank }} / {{ row.shadow_total }}
                  </span>
                  <div v-if="row.officials_total > 0" class="rank-sub mono num">
                    胜 {{ row.officials_beaten }}/{{ row.officials_total }} 官模
                  </div>
                </template>
                <span v-else style="color: var(--text-muted);">—</span>
              </td>
              <td v-if="lbSchema.show_ci" class="right mono num" style="font-size: 12.5px; color: var(--text-secondary);">
                {{ row.ci_low !== null && row.ci_high !== null ? `${row.ci_low} ~ ${row.ci_high}` : "—" }}
              </td>
              <td class="right mono num">{{ row.matches }}</td>
              <td v-if="lbSchema.show_win_rate" class="right mono num">
                {{ row.matches > 0 ? `${row.win_rate}%` : "—" }}
              </td>
              <td v-if="lbSchema.show_avg_score" class="right mono num">
                {{ row.matches > 0 ? row.avg_score : "—" }}
              </td>
              <td v-for="col in lbSchema.extra_columns || []" :key="col.key" class="right mono num">
                {{
                  row.extra_metrics && row.extra_metrics[col.key] !== null && row.extra_metrics[col.key] !== undefined
                    ? `${row.extra_metrics[col.key]}${col.unit || ""}`
                    : "—"
                }}
              </td>
              <td class="right" @click.stop>
                <div style="display: inline-flex; gap: 6px; align-items: center;">
                  <button
                    v-if="track === 'player' && row.matches > 0 && (row.shadow_standings || []).length"
                    class="btn btn-sm"
                    @click="openShadowModal(row)"
                  >
                    官赛详情
                  </button>
                  <button class="btn btn-ghost btn-sm" @click="jumpToSingleReplays(row)">查回放</button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
        <div v-else class="empty-state">
          {{ track === "player" ? "暂无玩家上榜记录（提交策略并运行评测即可上榜）" : "暂无匹配记录" }}
        </div>
      </div>

      <!-- Shadow K+1 Re-Ranking Detail Modal (Shows Official Models' Recalculated Scores for This Player!) -->
      <div v-if="selectedShadowPlayer" class="modal-backdrop" @click.self="selectedShadowPlayer = null">
        <div class="modal-card shadow-modal">
          <div class="shadow-modal-head">
            <div>
              <div style="display: flex; align-items: center; gap: 10px; flex-wrap: wrap;">
                <span class="color-dot" :style="{ background: selectedShadowPlayer.accent_color || '#0F62FE' }"></span>
                <h2 style="font-size: 18px;">{{ selectedShadowPlayer.name }}</h2>
                <span v-if="selectedShadowPlayer.submission_version" class="pill mono">v{{ selectedShadowPlayer.submission_version }}</span>
                <span v-if="activeShadowView.shadow_rank" class="pill pill--accent mono num">
                  模拟入赛 #{{ activeShadowView.shadow_rank }} / {{ activeShadowView.shadow_total }}
                </span>
              </div>
              <p class="sub-line" style="margin-top: 6px;">
                本轮将「{{ selectedShadowPlayer.name }}」与官方模型合并做独立 K+1 重排（复用官方底盘局，不影响纯官方榜与其它玩家）。
              </p>
            </div>
            <button class="btn btn-ghost btn-sm" @click="selectedShadowPlayer = null">关闭</button>
          </div>

          <div v-if="shadowModalTabs.length > 1" class="segmented" style="margin: 14px 0;">
            <button
              v-for="tab in shadowModalTabs"
              :key="tab.key"
              :class="{ active: shadowModalTab === tab.key }"
              @click="shadowModalTab = tab.key"
            >
              {{ tab.label }}
            </button>
          </div>

          <table v-if="(activeShadowView.shadow_standings || []).length" class="data-table">
            <thead>
              <tr>
                <th style="width: 64px;">名次</th>
                <th>选手（本轮 K+1 重排）</th>
                <th class="right">本轮重排分</th>
                <th class="right">纯官方榜分</th>
                <th class="right">加入后变动</th>
                <th v-if="shadowModalTab === 'overall' && (arena?.modes?.length || 0) > 1">各模式重排小分</th>
                <th class="right">对局</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="s in activeShadowView.shadow_standings"
                :key="s.row_key"
                :class="{ 'row-player-highlight': s.is_player }"
              >
                <td class="mono num" style="font-weight: 600;">{{ s.rank ? `#${s.rank}` : "—" }}</td>
                <td>
                  <div class="entity-cell">
                    <span class="color-dot" :style="{ background: s.accent_color || '#0F62FE' }"></span>
                    <div>
                      <div style="display: flex; align-items: center; gap: 6px; flex-wrap: wrap;">
                        <span style="font-weight: 600;">{{ s.name }}</span>
                        <span v-if="s.is_player" class="pill pill--accent">本玩家</span>
                        <span v-else class="pill">官模</span>
                      </div>
                      <div v-if="!s.is_player && s.model_name && !String(s.name || '').includes(s.model_name)" class="sub-line">
                        {{ s.model_name }} · {{ s.harness_name }}
                      </div>
                    </div>
                  </div>
                </td>
                <td class="right mono num" style="font-weight: 700; font-size: 14.5px;">
                  {{ s.matches > 0 ? s.rating : "—" }}
                </td>
                <td class="right mono num" style="color: var(--text-secondary);">
                  {{ !s.is_player && s.official_rating !== null && s.official_rating !== undefined ? s.official_rating : "—" }}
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
                <td class="right mono num">{{ s.matches }}</td>
              </tr>
            </tbody>
          </table>
          <div v-else class="empty-state">该模式暂无重排明细</div>

          <div class="shadow-modal-foot">
            <span class="plan-hint">
              对局数据仅统计该玩家当前版本（v{{ selectedShadowPlayer.submission_version || 1 }}）对阵官方模型的评测局。
            </span>
            <button
              class="btn btn-primary btn-sm"
              @click="openShadowPlayerReplays"
            >
              查看该玩家全部评测回放 →
            </button>
          </div>
        </div>
      </div>

      <!-- TAB 2: Matches & Specific Matchup / Combo Replay Finder -->
      <div v-if="mainTab === 'matches'" class="section" style="margin-top: 28px;">
        <div class="filter-bar">
          <select v-model="matchFilter.track" class="select" style="width: 150px;" @change="onMatchTrackChange">
            <option value="">全部赛道</option>
            <option value="admin_benchmark">管理员基准</option>
            <option value="player_ranked">玩家评测</option>
            <option value="player_vs_official">单局切磋</option>
          </select>

          <select v-model="matchFilter.mode" class="select" style="width: 140px;" @change="loadFilteredMatches">
            <option value="">全部模式</option>
            <option v-for="m in arena.modes" :key="m.key" :value="m.key">{{ m.label }}</option>
          </select>

          <select v-model="matchFilter.map" class="select" style="width: 160px;" @change="loadFilteredMatches">
            <option value="">全部地图 / 关卡</option>
            <option v-for="sc in allArenaScenarios" :key="sc.key" :value="sc.key">{{ sc.label }}</option>
          </select>

          <input
            v-model="matchFilter.q"
            class="input"
            style="width: 220px;"
            placeholder="关键词（名称 / 地图 / 胜者）"
            @keyup.enter="loadFilteredMatches"
          />

          <button class="btn btn-sm" @click="loadFilteredMatches">筛选</button>
          <button
            v-if="hasActiveMatchFilters"
            class="btn btn-ghost btn-sm"
            @click="resetMatchFilters"
          >
            重置
          </button>
        </div>

        <!-- Multi-select contestant chips for exact matchup/combo lookup (supports Player + Anchor combos!) -->
        <div v-if="playerCandidates.length && matchFilter.track !== 'admin_benchmark'" class="combo-selector">
          <span class="combo-label">玩家角色：</span>
          <button
            v-for="cand in playerCandidates"
            :key="cand.slug"
            class="chip-toggle"
            :class="{ active: matchFilter.characterSlugs.includes(cand.slug) }"
            @click="togglePlayerChip(cand.slug)"
          >
            <span class="color-dot" :style="{ background: cand.color }"></span>
            <span>{{ cand.label }}</span>
          </button>
        </div>

        <div v-if="benchmarks.length" class="combo-selector">
          <span class="combo-label">官模基准：</span>
          <button
            v-for="b in benchmarks"
            :key="b.id"
            class="chip-toggle"
            :class="{ active: matchFilter.benchmarkIds.includes(b.id) }"
            @click="toggleBenchChip(b.id)"
          >
            <span class="color-dot" :style="{ background: b.accent_color || '#0F62FE' }"></span>
            <span>{{ b.label }}</span>
          </button>
        </div>

        <div v-if="h2hSummary" class="h2h-strip mono num">
          {{ h2hSummary }}
        </div>

        <table v-if="arenaMatches.length" class="data-table">
          <thead>
            <tr>
              <th>#</th>
              <th>赛道</th>
              <th>模式 / 场景</th>
              <th>参赛方</th>
              <th>结果</th>
              <th class="right">回放</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="m in arenaMatches"
              :key="m.id"
              class="clickable"
              @click="router.push(`/matches/${m.id}`)"
            >
              <td class="mono num">#{{ m.id }}</td>
              <td>
                <span class="track-text" :class="m.track === 'admin_benchmark' ? 'track-text--accent' : m.track === 'player_vs_official' ? 'track-text--warn' : ''">
                  {{ m.track === "player_ranked" ? "玩家评测" : m.track === "admin_benchmark" ? "官模基准" : "单局切磋" }}
                </span>
              </td>
              <td class="mono" style="font-size: 12.5px; color: var(--text-secondary);">
                {{ m.mode_key }} · {{ m.map_name }}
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
              <td class="right" style="color: var(--text); font-weight: 500; white-space: nowrap;">观看 →</td>
            </tr>
          </tbody>
        </table>
        <div v-else class="empty-state">当前组合条件下暂无对局回放</div>
      </div>

      <!-- TAB 3: Rules & Progressive API Brief -->
      <div v-if="mainTab === 'brief'" class="section" style="margin-top: 28px;">
        <div v-if="briefNotice" class="banner banner--success">{{ briefNotice }}</div>
        <div v-if="briefError" class="banner banner--error">{{ briefError }}</div>
        <div>
          <div class="section-head" style="margin-bottom: 12px;">
            <h2>规则说明（GET /api/v1/arenas/{{ arena.slug }}/brief）</h2>
            <div style="display: flex; gap: 8px;">
              <button
                v-if="authState.user?.is_admin && !editingBrief"
                class="btn btn-sm"
                @click="startEditBrief"
              >
                编辑规则提示词
              </button>
              <template v-if="editingBrief">
                <button class="btn btn-primary btn-sm" :disabled="savingBrief" @click="saveInlineBrief">
                  {{ savingBrief ? "保存中…" : "保存修改" }}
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

        <div v-if="starterCode" style="margin-top: 32px;">
          <div class="section-head" style="margin-bottom: 12px;">
            <h2>初始模板（GET /api/v1/arenas/{{ arena.slug }}/starter）</h2>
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

interface CompareItem {
  kind: "char" | "bench";
  value: string;
}

const route = useRoute();
const router = useRouter();
const slug = computed(() => String(route.params.slug || "boomerang"));

const arena = ref<any>(null);
const track = ref<"player" | "admin">("player");
const modeKey = ref("overall");
const mainTab = ref<"leaderboard" | "matches" | "brief">("leaderboard");

const leaderboard = ref<any>({});
const playerBoardEntries = ref<any[]>([]);
const arenaMatches = ref<any[]>([]);
const totalMatchedCount = ref(0);
const benchmarks = ref<any[]>([]);
const myCharacters = ref<any[]>([]);

// Player Evaluation state & polling
const selectedCharSlug = ref("");
const evalPlan = ref<any>(null);
const activeEvalRun = ref<any>(null);
const evalStarting = ref(false);
let evalPollTimer: ReturnType<typeof setTimeout> | null = null;

// Optional single-match unranked practice vs official model
const practiceMode = ref("duel");
const selectedBenchmarkId = ref<number | "">("");
const practiceBusy = ref(false);

const actionError = ref("");
const actionNotice = ref("");

// Leaderboard search, category, multi-select compare, and K+1 shadow detail modal
const lbSearch = ref("");
const lbCategory = ref("");
const selectedCompareItems = ref<CompareItem[]>([]);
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

// Match / Combo Replay Finder filters
const matchFilter = ref({
  track: "",
  mode: "",
  map: "",
  q: "",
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
  primary_label: "实力分",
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

function activeSubVersionFor(ch: any): number {
  const sub = (ch.active_submissions || []).find((s: any) => s.arena_slug === slug.value);
  return sub?.version_number ?? 1;
}

function formatSubmissionBadge(fmt: string) {
  if (fmt === "polyglot_bot") return "Python / C++17";
  if (fmt === "cpp_single_file") return "C++17";
  if (fmt === "json_config") return "JSON Config";
  if (fmt === "file_bundle") return "Multi-File Bundle";
  return "Single .py";
}

const allArenaScenarios = computed(() => {
  const seen = new Set<string>();
  const out: { key: string; label: string }[] = [];
  for (const m of arena.value?.modes || []) {
    const scList = m.scenarios?.length
      ? m.scenarios
      : (m.maps || []).map((k: string) => ({ key: k, label: k }));
    for (const sc of scList) {
      if (!seen.has(sc.key)) {
        seen.add(sc.key);
        out.push({ key: sc.key, label: sc.label || sc.key });
      }
    }
  }
  return out;
});

const harnessOptions = computed(() => {
  const s = new Set<string>();
  for (const r of leaderboard.value?.entries || []) {
    if (r.harness_name) s.add(r.harness_name);
  }
  return Array.from(s);
});

const filteredLeaderboardRows = computed(() => {
  const rows = leaderboard.value?.entries || [];
  const kw = lbSearch.value.trim().toLowerCase();
  return rows.filter((r: any) => {
    if (track.value === "admin" && lbCategory.value && r.harness_name !== lbCategory.value) {
      return false;
    }
    if (track.value === "player") {
      if (lbCategory.value === "players_only" && r.is_reference) return false;
      if (lbCategory.value === "refs_only" && !r.is_reference) return false;
      if (lbCategory.value === "public" && (r.is_reference || !r.is_model_public)) return false;
      if (lbCategory.value === "hidden" && (r.is_reference || r.is_model_public)) return false;
    }
    if (kw) {
      const hay = `${r.name || ""} ${r.model_name || ""} ${r.harness_name || ""} ${r.owner_username || ""} ${r.prompt_version || ""}`.toLowerCase();
      if (!hay.includes(kw)) return false;
    }
    return true;
  });
});

const playerCandidates = computed(() =>
  playerBoardEntries.value
    .filter((e: any) => !e.is_reference && e.slug)
    .map((e: any) => ({
      slug: String(e.slug),
      label: e.name,
      color: e.accent_color || "#0F62FE",
    }))
);

const hasActiveMatchFilters = computed(
  () =>
    Boolean(
      matchFilter.value.track ||
        matchFilter.value.mode ||
        matchFilter.value.map ||
        matchFilter.value.q ||
        matchFilter.value.benchmarkIds.length ||
        matchFilter.value.characterSlugs.length
    )
);

const h2hSummary = computed(() => {
  const n = arenaMatches.value.length;
  if (!n) return "";
  const totalSelected = matchFilter.value.benchmarkIds.length + matchFilter.value.characterSlugs.length;
  if (totalSelected < 2) {
    return totalMatchedCount.value > n ? `共命中 ${totalMatchedCount.value} 局（当前显示最近 ${n} 局）` : `共命中 ${n} 局`;
  }
  const wins = new Map<string, number>();
  const benchSet = new Set(matchFilter.value.benchmarkIds.map(String));
  const charSet = new Set(matchFilter.value.characterSlugs);
  for (const m of arenaMatches.value) {
    for (const p of m.participants || []) {
      const matched =
        (p.benchmark_entry_id && benchSet.has(String(p.benchmark_entry_id))) ||
        (p.character_slug && charSet.has(String(p.character_slug)));
      if (matched && p.is_winner) {
        wins.set(p.display_name, (wins.get(p.display_name) || 0) + 1);
      }
    }
  }
  const parts = Array.from(wins.entries()).map(([nm, w]) => `${nm} 胜 ${w}`);
  return `同场组合共 ${totalMatchedCount.value} 局${parts.length ? " · " + parts.join(" / ") : ""}`;
});

function rowCompareItem(row: any): CompareItem {
  if (row.is_reference || track.value === "admin") {
    return { kind: "bench", value: String(row.entity_id) };
  }
  return { kind: "char", value: String(row.slug) };
}

function isCompareSelected(row: any) {
  const it = rowCompareItem(row);
  return selectedCompareItems.value.some((x) => x.kind === it.kind && x.value === it.value);
}

function toggleCompare(row: any) {
  const it = rowCompareItem(row);
  const idx = selectedCompareItems.value.findIndex((x) => x.kind === it.kind && x.value === it.value);
  if (idx >= 0) selectedCompareItems.value.splice(idx, 1);
  else selectedCompareItems.value.push(it);
}

function jumpToSingleReplays(row: any) {
  selectedCompareItems.value = [rowCompareItem(row)];
  jumpToComboReplays();
}

function jumpToComboReplays() {
  const chars = selectedCompareItems.value.filter((x) => x.kind === "char").map((x) => x.value);
  const benches = selectedCompareItems.value.filter((x) => x.kind === "bench").map((x) => Number(x.value));
  matchFilter.value.q = "";
  matchFilter.value.map = "";
  matchFilter.value.mode = modeKey.value === "overall" ? "" : modeKey.value;
  matchFilter.value.characterSlugs = chars;
  matchFilter.value.benchmarkIds = benches;
  if (chars.length > 0) {
    matchFilter.value.track = "player_ranked";
  } else if (benches.length > 0) {
    matchFilter.value.track = "admin_benchmark";
  }
  mainTab.value = "matches";
  loadFilteredMatches();
}

function togglePlayerChip(cslug: string) {
  const idx = matchFilter.value.characterSlugs.indexOf(cslug);
  if (idx >= 0) matchFilter.value.characterSlugs.splice(idx, 1);
  else matchFilter.value.characterSlugs.push(cslug);
  loadFilteredMatches();
}

function toggleBenchChip(bid: number) {
  const idx = matchFilter.value.benchmarkIds.indexOf(bid);
  if (idx >= 0) matchFilter.value.benchmarkIds.splice(idx, 1);
  else matchFilter.value.benchmarkIds.push(bid);
  loadFilteredMatches();
}

function onMatchTrackChange() {
  if (matchFilter.value.track === "admin_benchmark") {
    matchFilter.value.characterSlugs = [];
  }
  loadFilteredMatches();
}

function resetMatchFilters() {
  matchFilter.value = { track: "", mode: "", map: "", q: "", benchmarkIds: [], characterSlugs: [] };
  loadFilteredMatches();
}

function evalStatusText(st: string) {
  if (st === "pending") return "排队中";
  if (st === "running") return "评测中";
  if (st === "completed") return "已完成";
  if (st === "cancelled") return "已取消";
  if (st === "failed") return "失败";
  return st;
}

function evalStatusPill(st: string) {
  if (st === "completed") return "pill--success";
  if (st === "running" || st === "pending") return "pill--accent";
  if (st === "failed") return "pill--danger";
  return "pill--warning";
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
      actionNotice.value = `评测完成！「${res.run.character_name}」v${res.run.submission_version} 已完成 ${res.run.completed_matches} 局并更新玩家榜排名。`;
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
    const runs = res.runs || [];
    const running = runs.find((r: any) => r.status === "pending" || r.status === "running");
    if (running) {
      activeEvalRun.value = running;
      pollEvalRun(running.id);
    }
  } catch {
    // ignore if unauthorized
  }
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
  params.set("limit", "60");
  if (matchFilter.value.track) params.set("track", matchFilter.value.track);
  if (matchFilter.value.mode) params.set("mode", matchFilter.value.mode);
  if (matchFilter.value.map) params.set("map", matchFilter.value.map);
  if (matchFilter.value.q.trim()) params.set("q", matchFilter.value.q.trim());
  if (matchFilter.value.benchmarkIds.length) {
    params.set("benchmark_entries", matchFilter.value.benchmarkIds.join(","));
  }
  if (matchFilter.value.characterSlugs.length) {
    params.set("characters", matchFilter.value.characterSlugs.join(","));
  }
  const mRes = await apiRequest(`/api/v1/matches?${params.toString()}`);
  arenaMatches.value = mRes.matches || [];
  totalMatchedCount.value = mRes.total ?? arenaMatches.value.length;
}

async function loadLeaderboard() {
  leaderboard.value = await apiRequest(
    `/api/v1/arenas/${slug.value}/leaderboard?track=${track.value}&mode=${modeKey.value}`
  );
  if (leaderboard.value?.mode_key) {
    modeKey.value = leaderboard.value.mode_key;
  }
  if (track.value === "player") {
    playerBoardEntries.value = leaderboard.value.entries || [];
  }
}

async function loadAll() {
  stopEvalPolling();
  const [aRes, bRes, plRes] = await Promise.all([
    apiRequest(`/api/v1/arenas/${slug.value}`),
    apiRequest(`/api/v1/arenas/${slug.value}/benchmarks`),
    apiRequest(`/api/v1/arenas/${slug.value}/leaderboard?track=player&mode=overall`),
  ]);
  arena.value = aRes.arena;
  benchmarks.value = bRes.entries || [];
  playerBoardEntries.value = plRes.entries || [];
  if (arena.value?.modes?.length) {
    practiceMode.value = arena.value.modes[0].key;
    modeKey.value = arena.value.modes.length > 1 ? "overall" : arena.value.modes[0].key;
  }
  if (benchmarks.value.length) {
    selectedBenchmarkId.value = benchmarks.value[0].id;
  }
  await Promise.all([loadLeaderboard(), loadFilteredMatches(), loadMyChars(), loadExistingEvalRuns()]);

  // Optional query param from StudioView: ?char=<slug>&autoEval=1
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
    briefNotice.value = "规则提示词已更新并立即生效。";
  } catch (e: any) {
    briefError.value = e.message || "保存失败";
  } finally {
    savingBrief.value = false;
  }
}

function switchTrack(t: "player" | "admin") {
  track.value = t;
  lbCategory.value = "";
  lbSearch.value = "";
  selectedCompareItems.value = [];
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

watch(() => authState.user, () => {
  loadMyChars();
  loadExistingEvalRuns();
});
watch(slug, () => {
  briefText.value = "";
  starterCode.value = "";
  selectedCompareItems.value = [];
  activeEvalRun.value = null;
  actionNotice.value = "";
  actionError.value = "";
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

.arena-meta-line {
  margin-top: 8px;
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  font-size: 13.5px;
  color: var(--text-muted);
}

.sub-scores {
  display: flex;
  flex-direction: column;
  gap: 3px;
  font-size: 12px;
  color: var(--text-secondary);
}

.sub-score-item {
  white-space: nowrap;
}

.track-text {
  font-size: 13px;
  color: var(--text-secondary);
  white-space: nowrap;
}

.track-text--accent {
  color: var(--accent);
  font-weight: 500;
}

.track-text--warn {
  color: var(--warning);
}

.action-strip {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  margin-bottom: 24px;
  padding-bottom: 24px;
  border-bottom: 1px solid var(--hairline);
}

.plan-hint {
  font-size: 12.5px;
  color: var(--text-secondary);
}

.practice-group {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  margin-left: auto;
  flex-wrap: wrap;
}

.eval-progress-panel {
  padding: 16px 20px;
  margin-bottom: 24px;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.eval-progress-head,
.eval-progress-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
}

.progress-track {
  width: 100%;
  height: 6px;
  border-radius: var(--radius-pill);
  background: var(--border);
  overflow: hidden;
}

.progress-fill {
  height: 100%;
  background: var(--accent);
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
  margin-bottom: 16px;
}

.filter-bar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  margin-bottom: 20px;
}

.combo-pill-bar {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  margin-left: auto;
}

.combo-selector {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 14px;
}

.combo-label {
  font-size: 12.5px;
  color: var(--text-secondary);
}

.chip-toggle {
  display: inline-flex;
  align-items: center;
  gap: 6px;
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

.h2h-strip {
  margin-bottom: 16px;
  padding: 10px 14px;
  border-radius: var(--radius-sm);
  background: var(--surface);
  font-size: 13px;
  color: var(--text);
}

.lb-meta {
  font-size: 12.5px;
  color: var(--text-secondary);
}

.row-reference {
  background: var(--surface);
}

.rank-sub {
  font-size: 11px;
  color: var(--text-muted);
  margin-top: 2px;
}

.entity-cell {
  display: flex;
  align-items: center;
  gap: 10px;
}

.sub-line {
  font-size: 12px;
  color: var(--text-secondary);
  margin-top: 2px;
}

.pill-row {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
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
  width: min(960px, 100%);
  max-height: 86vh;
  overflow-y: auto;
  background: var(--bg);
  border: 1px solid var(--hairline);
  border-radius: 24px;
  padding: 28px 32px;
  box-shadow: 0 24px 64px rgba(18, 19, 23, 0.18);
}

.shadow-modal .data-table td {
  padding: 12px 12px;
}

.shadow-modal-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
}

.shadow-modal-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  margin-top: 18px;
  padding-top: 14px;
  border-top: 1px solid var(--hairline);
}

.row-player-highlight {
  background: var(--accent-tint);
}

.delta-up {
  color: var(--success, #16a34a);
  font-weight: 600;
}

.delta-down {
  color: var(--danger, #dc2626);
  font-weight: 600;
}

.delta-flat {
  color: var(--text-muted);
}
</style>
