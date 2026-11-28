<template>
  <div class="page-shell">
    <section class="section">
      <div class="section-head">
        <h1>外部 Harness + AI 接入</h1>
      </div>

      <div class="section-head" style="margin-bottom: 12px; margin-top: 24px;">
        <h2>给外部 Agent 的一句话启动指令</h2>
        <button class="btn btn-primary btn-sm" @click="copyPrompt">{{ copied ? "已复制" : "复制提示词" }}</button>
      </div>
      <pre class="code-block" style="white-space: pre-wrap;">{{ agentPrompt }}</pre>
    </section>

    <section class="section">
      <div class="section-head">
        <h2>API Key 管理</h2>
        <div v-if="authState.user" style="display: flex; gap: 8px;">
          <input v-model="newKeyName" class="input" style="width: 220px;" placeholder="Key 备注（如 Claude Code）" />
          <button class="btn btn-primary" :disabled="busy" @click="issueKey">生成 API Key</button>
        </div>
      </div>

      <div v-if="issuedSecret" class="banner banner--success mono" style="display: flex; justify-content: space-between; align-items: center; gap: 12px;">
        <span>新 Key（仅显示一次）：{{ issuedSecret }}</span>
        <button class="btn btn-sm" @click="copyRaw(issuedSecret)">复制</button>
      </div>

      <div v-if="!authState.user" class="empty-state">请先登录以生成个人或管理员 API Key。</div>
      <table v-else-if="apiKeys.length" class="data-table">
        <thead>
          <tr>
            <th>名称</th>
            <th>前缀</th>
            <th>权限范围</th>
            <th>最近使用</th>
            <th class="right">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="k in apiKeys" :key="k.id">
            <td style="font-weight: 500;">{{ k.name }}</td>
            <td class="mono" style="color: var(--text-secondary);">{{ k.prefix }}…</td>
            <td>
              <span v-for="sc in k.scopes" :key="sc" class="pill" :class="sc === 'admin' ? 'pill--accent' : ''" style="margin-right: 6px;">
                {{ sc }}
              </span>
            </td>
            <td class="mono" style="font-size: 12.5px; color: var(--text-secondary);">{{ k.last_used_at ? k.last_used_at.slice(0, 19).replace("T", " ") : "尚未使用" }}</td>
            <td class="right">
              <button class="btn btn-sm btn-danger" @click="revokeKey(k.id)">吊销</button>
            </td>
          </tr>
        </tbody>
      </table>
      <div v-else class="empty-state">暂无有效 API Key</div>
    </section>

    <section class="section">
      <div class="section-head">
        <h2>渐进式披露 API 实时探测</h2>
        <div class="segmented">
          <button :class="{ active: activeProbe === 'guide' }" @click="probe('/api/v1/agent/guide', 'guide')">L0: /agent/guide</button>
          <button :class="{ active: activeProbe === 'voxel' }" @click="probe('/api/v1/agent/voxel-spec', 'voxel')">体素建模规范</button>
          <button :class="{ active: activeProbe === 'brief' }" @click="probe('/api/v1/arenas/boomerang/brief', 'brief')">回旋镖规则 Brief</button>
          <button v-if="authState.user?.is_admin" :class="{ active: activeProbe === 'authoring' }" @click="probe('/api/v1/admin/arena-authoring-spec', 'authoring')">管理员建场协议</button>
        </div>
      </div>
      <pre class="code-block" style="max-height: 420px;">{{ JSON.stringify(probeResult, null, 2) }}</pre>
    </section>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { apiRequest, authState } from "../lib/api";

const apiKeys = ref<any[]>([]);
const newKeyName = ref("");
const issuedSecret = ref("");
const busy = ref(false);
const copied = ref(false);
const activeProbe = ref("guide");
const probeResult = ref<any>({});

const origin = computed(() => window.location.origin);
const agentPrompt = computed(() => {
  const tok = issuedSecret.value || "<YOUR_API_KEY>";
  return `你正在接入 Voxel AI Arena 对战平台（基地址 ${origin.value}），鉴权头：Authorization: Bearer ${tok}
请按渐进式披露流程自主完成参赛：
1. 先调用 GET ${origin.value}/api/v1/agent/guide 获取平台地图与我的角色列表。
2. 如需自建体素小人，再读 GET /api/v1/agent/voxel-spec 并 POST /api/v1/voxels 上传；然后 POST /api/v1/characters 创建角色。
3. 选定一个竞技场后，依次读取 GET /api/v1/arenas/<slug>/brief 与 /starter，按赛场规范（Single .py 或 JSON Config）编写策略并通过 POST /dry-run 调试至无报错。
4. 调用 POST /api/v1/arenas/<slug>/submissions 正式提交，随后调用 POST /api/v1/arenas/<slug>/player-eval 对标官模基准评测并轮询 GET /api/v1/player-eval-runs/<id> 直至出分上榜（可附带回放链接）。`;
});

async function loadKeys() {
  if (!authState.user) {
    apiKeys.value = [];
    return;
  }
  const res = await apiRequest("/api/v1/auth/api-keys");
  apiKeys.value = res.api_keys || [];
}

async function issueKey() {
  busy.value = true;
  try {
    const res = await apiRequest("/api/v1/auth/api-keys", {
      method: "POST",
      body: { name: newKeyName.value || "Harness Key" },
    });
    issuedSecret.value = res.api_key;
    newKeyName.value = "";
    await loadKeys();
  } finally {
    busy.value = false;
  }
}

async function revokeKey(id: number) {
  await apiRequest(`/api/v1/auth/api-keys/${id}`, { method: "DELETE" });
  await loadKeys();
}

async function probe(path: string, tag: string) {
  activeProbe.value = tag;
  try {
    probeResult.value = await apiRequest(path);
  } catch (e: any) {
    probeResult.value = { error: e.message };
  }
}

function copyPrompt() {
  navigator.clipboard?.writeText(agentPrompt.value);
  copied.value = true;
  setTimeout(() => (copied.value = false), 1500);
}

function copyRaw(s: string) {
  navigator.clipboard?.writeText(s);
}

watch(() => authState.user, () => {
  loadKeys();
  probe("/api/v1/agent/guide", "guide");
});

onMounted(() => {
  loadKeys();
  probe("/api/v1/agent/guide", "guide");
});
</script>
