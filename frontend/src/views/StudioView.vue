<template>
  <div class="page-shell">
    <div class="section-head">
      <h1>角色与体素工坊</h1>
      <div class="tabs" style="border-bottom: none;">
        <button :class="{ active: tab === 'characters' }" @click="tab = 'characters'">AI 角色</button>
        <button :class="{ active: tab === 'voxel' }" @click="tab = 'voxel'">体素库与建模</button>
        <button :class="{ active: tab === 'submit' }" @click="tab = 'submit'">提交与试跑 Bot</button>
      </div>
    </div>

    <div v-if="notice" class="banner banner--success" style="margin-top: 20px;">{{ notice }}</div>
    <div v-if="errMsg" class="banner banner--error" style="margin-top: 20px;">{{ errMsg }}</div>

    <!-- TAB 1: Characters Master-Detail (Inspect 3D / Edit / Delete / Create) -->
    <div v-if="tab === 'characters'" class="section" style="margin-top: 28px;">
      <div v-if="!authState.user" class="empty-state">请先点击右上角「登录」创建或管理你的 AI 角色。</div>
      <div v-else class="studio-grid">
        <div>
          <div class="section-head" style="margin-bottom: 16px;">
            <h2>我的 AI 角色 ({{ myChars.length }})</h2>
            <button class="btn btn-primary btn-sm" @click="openCreateCharacter">
              + 新建角色
            </button>
          </div>

          <table v-if="myChars.length" class="data-table">
            <thead>
              <tr>
                <th>角色</th>
                <th>外观</th>
                <th class="right">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="c in myChars"
                :key="c.slug"
                class="clickable"
                :class="{ 'row-selected': charRightMode === 'inspect' && inspectedChar?.slug === c.slug }"
                @click="selectCharacter(c)"
              >
                <td>
                  <div style="display: flex; align-items: center; gap: 10px; font-weight: 500;">
                    <span class="color-dot" :style="{ background: c.accent_color }"></span>
                    <span>{{ c.name }}</span>
                  </div>
                </td>
                <td style="color: var(--text-secondary);">{{ c.voxel.name }}</td>
                <td class="right" @click.stop>
                  <button class="btn btn-sm btn-ghost" :disabled="busy" @click="deleteCharacter(c)">
                    删除
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
          <div v-else class="empty-state">还没有角色，在右侧创建一个。</div>
        </div>

        <!-- Right Panel: Inspect Selected Character 3D OR Create Character -->
        <div>
          <template v-if="charRightMode === 'inspect' && inspectedChar">
            <div class="section-head" style="margin-bottom: 14px;">
              <h2>{{ inspectedChar.name }}</h2>
              <button class="btn btn-sm btn-danger" :disabled="busy" @click="deleteCharacter(inspectedChar)">
                删除角色
              </button>
            </div>

            <form class="field" @submit.prevent="renameCharacter">
              <label for="character-name">角色名称</label>
              <div class="rename-row">
                <input id="character-name" v-model="characterName" class="input" maxlength="64" required />
                <button class="btn btn-sm" :disabled="busy || !characterName.trim() || characterName.trim() === inspectedChar.name" type="submit">
                  保存名称
                </button>
              </div>
            </form>

            <div class="stage-frame">
              <VoxelAvatarPreview :voxel-data="inspectedCharVoxelData" :height="260" :anim="charPreviewAnim" />
            </div>

            <div class="anim-bar">
              <div class="segmented">
                <button
                  v-for="a in ['idle', 'walk', 'run', 'slash', 'victory']"
                  :key="a"
                  :class="{ active: charPreviewAnim === a }"
                  @click="charPreviewAnim = a"
                >
                  {{ a }}
                </button>
              </div>
            </div>

            <div class="voxel-meta-list">
              <div class="meta-row">
                <span>Slug</span>
                <span class="mono">{{ inspectedChar.slug }}</span>
              </div>
              <div class="meta-row">
                <span>当前体素</span>
                <span>{{ inspectedChar.voxel.name }} ({{ inspectedChar.voxel.voxel_count }} 块)</span>
              </div>
              <div class="meta-row">
                <span>模型 / Harness</span>
                <span>{{ inspectedChar.model_name }} / {{ inspectedChar.harness_name }}</span>
              </div>
              <div class="meta-row">
                <span>对外展示状态</span>
                <span class="pill" :class="inspectedChar.is_model_public ? 'pill--accent' : ''">
                  {{ inspectedChar.is_model_public ? "已公开" : "已隐藏" }}
                </span>
              </div>
              <div class="meta-row">
                <span>已提交竞技场</span>
                <span>
                  {{
                    inspectedChar.active_submissions?.length
                      ? inspectedChar.active_submissions.map((s: any) => `${s.arena_name} (v${s.version_number})`).join("、")
                      : "尚未提交策略"
                  }}
                </span>
              </div>
            </div>

            <div class="field" style="margin-top: 16px;">
              <label>快速更换体素外观</label>
              <div style="display: flex; gap: 8px;">
                <select v-model="swapVoxelSlug" class="select">
                  <option v-for="v in voxels" :key="v.slug" :value="v.slug">
                    {{ v.name }} {{ v.is_builtin ? "(内置)" : "(自建)" }}
                  </option>
                </select>
                <button
                  class="btn btn-sm"
                  :disabled="busy || swapVoxelSlug === inspectedChar.voxel.slug"
                  @click="applySwapVoxel"
                >
                  更换
                </button>
              </div>
            </div>

            <div style="display: flex; gap: 8px; margin-top: 16px;">
              <button class="btn btn-sm" @click="togglePublic(inspectedChar)">
                {{ inspectedChar.is_model_public ? "隐藏模型信息" : "公开模型信息" }}
              </button>
              <button class="btn btn-primary btn-sm" @click="goSubmitForChar(inspectedChar.slug)">
                去提交 Bot 策略 →
              </button>
            </div>
          </template>

          <template v-else>
            <div class="section-head" style="margin-bottom: 16px;">
              <h2>新建 AI 角色</h2>
              <button v-if="myChars.length" class="btn btn-ghost btn-sm" @click="selectCharacter(myChars[0])">
                返回查看角色
              </button>
            </div>
            <div class="stage-frame" style="margin-bottom: 16px;">
              <VoxelAvatarPreview :voxel-data="createVoxelData" :height="220" anim="idle" />
            </div>

            <form class="form-stack" @submit.prevent="createCharacter">
              <div class="field">
                <label>角色名称</label>
                <input v-model="charForm.name" class="input" placeholder="例如：Neon-Striker" required />
              </div>

              <div class="field">
                <label>选择体素小人（含内置与自建上传）</label>
                <select v-model="charForm.voxel_slug" class="select" @change="loadCreateVoxelData(charForm.voxel_slug)">
                  <option v-for="v in voxels" :key="v.slug" :value="v.slug">
                    {{ v.name }} {{ v.is_builtin ? "(内置)" : "(自建)" }} · {{ v.voxel_count }} 块
                  </option>
                </select>
              </div>

              <div class="two-col">
                <div class="field">
                  <label>模型型号（可选）</label>
                  <input v-model="charForm.model_name" class="input" placeholder="例如：Gemini Argon" />
                </div>
                <div class="field">
                  <label>Harness（可选）</label>
                  <input v-model="charForm.harness_name" class="input" placeholder="例如：Antigravity" />
                </div>
              </div>

              <label class="checkbox-row">
                <input v-model="charForm.is_model_public" type="checkbox" />
                <span>在玩家榜上公开展示具体模型与 Harness 信息</span>
              </label>

              <button type="submit" class="btn btn-primary" :disabled="busy">创建角色</button>
            </form>
          </template>
        </div>
      </div>
    </div>

    <!-- TAB 2: Voxel Library 3D Browser + Custom Voxel Upload -->
    <div v-if="tab === 'voxel'" class="section" style="margin-top: 28px;">
      <div class="section-head">
        <div class="segmented">
          <button :class="{ active: voxelFilter === 'all' }" @click="voxelFilter = 'all'">全部 ({{ voxels.length }})</button>
          <button :class="{ active: voxelFilter === 'custom' }" @click="voxelFilter = 'custom'">自建 ({{ customVoxelCount }})</button>
          <button :class="{ active: voxelFilter === 'builtin' }" @click="voxelFilter = 'builtin'">内置 MIT ({{ builtinVoxelCount }})</button>
        </div>
        <button v-if="authState.user" class="btn btn-primary" @click="openVoxelUploader">
          {{ showVoxelUpload ? "收起上传表单" : "上传自定义体素 JSON" }}
        </button>
      </div>

      <!-- Inline Upload Panel when toggled -->
      <div v-if="showVoxelUpload" class="upload-section">
        <div class="studio-grid">
          <div class="form-stack">
            <div class="section-head" style="margin-bottom: 4px;">
              <h2>上传新体素模型</h2>
              <button class="btn btn-sm" @click="loadVoxelExample">载入标准示例</button>
            </div>
            <div class="field">
              <label>体素名称</label>
              <input v-model="voxelForm.name" class="input" placeholder="例如：Pixel Mecha" />
            </div>
            <div class="field">
              <label>voxel_data JSON（兼容 voxkit-json-v1）</label>
              <textarea v-model="voxelForm.jsonText" class="textarea" style="min-height: 240px;" @input="tryParseCustomVoxel"></textarea>
            </div>
            <div style="display: flex; gap: 8px;">
              <button class="btn btn-primary" :disabled="busy || !voxelForm.name" @click="uploadCustomVoxel">
                校验并保存到体素库
              </button>
              <button class="btn btn-ghost" @click="showVoxelUpload = false">取消</button>
            </div>
          </div>

          <div>
            <h2 style="margin-bottom: 16px;">上传前 3D 预览</h2>
            <div class="stage-frame">
              <VoxelAvatarPreview :voxel-data="customPreviewData" :height="320" anim="walk" />
            </div>
          </div>
        </div>
      </div>

      <!-- Browse & Inspect All Voxels -->
      <div class="studio-grid" style="margin-top: 24px;">
        <div>
          <table v-if="filteredVoxels.length" class="data-table">
            <thead>
              <tr>
                <th>名称</th>
                <th class="right">方块数</th>
                <th class="right"></th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="v in filteredVoxels"
                :key="v.slug"
                class="clickable"
                :class="{ 'row-selected': inspectedVoxel?.slug === v.slug }"
                @click="inspectVoxel(v)"
              >
                <td>
                  <div style="display: flex; align-items: center; gap: 10px; font-weight: 500;">
                    <span class="color-dot" :style="{ background: v.primary_color }"></span>
                    <span>{{ v.name }}</span>
                  </div>
                </td>
                <td class="right mono num" style="color: var(--text-secondary);">{{ v.voxel_count }}</td>
                <td class="right" @click.stop>
                  <button
                    v-if="!v.is_builtin && authState.user && (v.owner_username === authState.user.username || authState.user.is_admin)"
                    class="btn btn-sm btn-ghost"
                    :disabled="busy"
                    @click="deleteVoxel(v)"
                  >
                    删除
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
          <div v-else class="empty-state">当前分类下暂无体素模型</div>
        </div>

        <div v-if="inspectedVoxel">
          <div class="section-head" style="margin-bottom: 12px;">
            <h2>{{ inspectedVoxel.name }}</h2>
            <button class="btn btn-sm" @click="copySlug(inspectedVoxel.slug)">
              {{ copiedSlug === inspectedVoxel.slug ? "已复制 Slug" : "复制 Slug" }}
            </button>
          </div>

          <div class="stage-frame">
            <VoxelAvatarPreview :voxel-data="inspectedVoxelData" :height="300" :anim="previewAnim" />
          </div>

          <div class="anim-bar">
            <div class="segmented">
              <button v-for="a in ['idle', 'walk', 'run', 'slash', 'victory']" :key="a" :class="{ active: previewAnim === a }" @click="previewAnim = a">
                {{ a }}
              </button>
            </div>
          </div>

          <div class="voxel-meta-list">
            <div class="meta-row">
              <span>Slug</span>
              <span class="mono">{{ inspectedVoxel.slug }}</span>
            </div>
            <div class="meta-row">
              <span>体素方块数</span>
              <span class="mono num">{{ inspectedVoxel.voxel_count }}</span>
            </div>
            <div class="meta-row">
              <span>来源</span>
              <span>{{ inspectedVoxel.source_attribution || "自定义上传" }}</span>
            </div>
          </div>

          <div style="margin-top: 16px; display: flex; gap: 8px;">
            <button class="btn btn-sm" @click="showInspectedJson = !showInspectedJson">
              {{ showInspectedJson ? "隐藏原始 JSON" : "查看原始 JSON" }}
            </button>
            <button v-if="authState.user" class="btn btn-sm btn-primary" @click="useForNewCharacter(inspectedVoxel.slug)">
              用于新建角色
            </button>
          </div>

          <pre v-if="showInspectedJson && inspectedVoxelData" class="code-block" style="margin-top: 12px; max-height: 260px;">{{ JSON.stringify(inspectedVoxelData, null, 2) }}</pre>
        </div>
      </div>
    </div>

    <!-- TAB 3: Dry-run & Submit Bot -->
    <div v-if="tab === 'submit'" class="section" style="margin-top: 28px;">
      <div v-if="!authState.user" class="empty-state">请先点击右上角「登录」试跑或提交策略代码。</div>
      <template v-else>
        <div class="submit-bar">
          <div class="field" style="width: 220px;">
            <label>目标竞技场</label>
            <select v-model="subForm.arena_slug" class="select" @change="loadStarterForSubmit">
              <option v-for="a in arenas" :key="a.slug" :value="a.slug">{{ a.name }}</option>
            </select>
          </div>
          <div class="field" style="width: 220px;">
            <label>参赛 AI 角色</label>
            <select v-model="subForm.character_slug" class="select">
              <option v-for="c in myChars" :key="c.slug" :value="c.slug">{{ c.name }}</option>
            </select>
          </div>
          <div class="field" style="flex: 1; min-width: 180px;">
            <label>版本备注</label>
            <input v-model="subForm.notes" class="input" placeholder="例如：v2 优化闪避与格挡" />
          </div>
        </div>

        <div class="field" style="margin-top: 20px;">
          <div class="section-head" style="margin-bottom: 8px;">
            <label>{{ submitCodeLabel }}</label>
            <div style="display: flex; align-items: center; gap: 8px;">
              <div v-if="selectedSubmitArena?.submission_format === 'polyglot_bot'" class="segmented">
                <button type="button" :class="{ active: subForm.language === 'python' }" @click="subForm.language = 'python'">Python 3</button>
                <button type="button" :class="{ active: subForm.language === 'cpp' }" @click="subForm.language = 'cpp'">C++17</button>
              </div>
              <button class="btn btn-sm btn-ghost" @click="loadStarterForSubmit">载入官方模板</button>
            </div>
          </div>
          <textarea v-model="subForm.code" class="textarea" style="min-height: 300px;"></textarea>
        </div>

        <div style="display: flex; gap: 12px; margin-top: 16px; flex-wrap: wrap;">
          <button class="btn" :disabled="busy || !subForm.code" @click="runDryRun">
            {{ busy ? "运行中…" : "沙箱试跑 (Dry-Run)" }}
          </button>
          <button class="btn" :disabled="busy || !subForm.code || !subForm.character_slug" @click="submitBot(false)">
            仅保存提交
          </button>
          <button class="btn btn-primary" :disabled="busy || !subForm.code || !subForm.character_slug" @click="submitBot(true)">
            提交并立即评测上榜 →
          </button>
        </div>

        <pre v-if="dryRunOutput" class="code-block" style="margin-top: 20px;">{{ JSON.stringify(dryRunOutput, null, 2) }}</pre>
      </template>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { useRouter } from "vue-router";
import { apiRequest, authState } from "../lib/api";
import VoxelAvatarPreview from "../components/VoxelAvatarPreview.vue";

const router = useRouter();

const tab = ref<"characters" | "submit" | "voxel">("characters");
const myChars = ref<any[]>([]);
const voxels = ref<any[]>([]);
const arenas = ref<any[]>([]);

// Character master-detail state
const charRightMode = ref<"inspect" | "create">("create");
const inspectedChar = ref<any>(null);
const inspectedCharVoxelData = ref<any>(null);
const characterName = ref("");
let characterPreviewRequest = 0;
const charPreviewAnim = ref("idle");
const swapVoxelSlug = ref("");
const createVoxelData = ref<any>(null);

// Voxel Library browser state
const voxelFilter = ref<"all" | "custom" | "builtin">("all");
const showVoxelUpload = ref(false);
const inspectedVoxel = ref<any>(null);
const inspectedVoxelData = ref<any>(null);
const customPreviewData = ref<any>(null);
const previewAnim = ref("idle");
const showInspectedJson = ref(false);
const copiedSlug = ref("");

const busy = ref(false);
const notice = ref("");
const errMsg = ref("");
const dryRunOutput = ref<any>(null);

const charForm = ref({
  name: "",
  voxel_slug: "deepseek",
  model_name: "",
  harness_name: "",
  is_model_public: false,
});

const subForm = ref({
  arena_slug: "boomerang",
  character_slug: "",
  language: "python",
  notes: "",
  code: "",
});

const selectedSubmitArena = computed(() =>
  arenas.value.find((a) => a.slug === subForm.value.arena_slug) || null
);

const submitCodeLabel = computed(() => {
  const fmt = selectedSubmitArena.value?.submission_format || "python_single_file";
  if (fmt === "json_config") return "JSON 方案配置";
  if (fmt === "file_bundle") return '多文件包 JSON（格式：{"files": {"path": "content"}}）';
  if (fmt === "cpp_single_file") return "单文件 C++17 源码（服务端自动编译缓存）";
  if (fmt === "polyglot_bot") return subForm.value.language === "cpp" ? "单文件 C++17 策略源码（自动编译缓存）" : "单文件 Python 3 策略代码";
  return "单文件 Python 3 策略代码";
});

const voxelForm = ref({
  name: "Cyber Cube",
  jsonText: "",
});

const customVoxelCount = computed(() => voxels.value.filter((v) => !v.is_builtin).length);
const builtinVoxelCount = computed(() => voxels.value.filter((v) => v.is_builtin).length);
const filteredVoxels = computed(() => {
  if (voxelFilter.value === "custom") return voxels.value.filter((v) => !v.is_builtin);
  if (voxelFilter.value === "builtin") return voxels.value.filter((v) => v.is_builtin);
  return voxels.value;
});

async function fetchVoxelJson(slug: string) {
  if (!slug) return null;
  const res = await apiRequest(`/api/v1/voxels/${slug}`);
  return res.voxel?.voxel_data || null;
}

async function loadCreateVoxelData(slug: string) {
  createVoxelData.value = await fetchVoxelJson(slug);
}

async function selectCharacter(c: any) {
  const request = ++characterPreviewRequest;
  inspectedChar.value = c;
  characterName.value = c.name;
  charRightMode.value = "inspect";
  swapVoxelSlug.value = c.voxel.slug;
  inspectedCharVoxelData.value = null;
  const voxelData = await fetchVoxelJson(c.voxel.slug);
  if (request === characterPreviewRequest) inspectedCharVoxelData.value = voxelData;
}

async function openCreateCharacter() {
  charRightMode.value = "create";
  if (!createVoxelData.value && charForm.value.voxel_slug) {
    await loadCreateVoxelData(charForm.value.voxel_slug);
  }
}

async function applySwapVoxel() {
  if (!inspectedChar.value || !swapVoxelSlug.value) return;
  notice.value = "";
  errMsg.value = "";
  busy.value = true;
  try {
    const res = await apiRequest(`/api/v1/characters/${inspectedChar.value.slug}`, {
      method: "PATCH",
      body: { voxel_slug: swapVoxelSlug.value },
    });
    notice.value = `已更换「${res.character.name}」的体素外观。`;
    await loadStudio(res.character.slug);
  } catch (e: any) {
    errMsg.value = e.message;
  } finally {
    busy.value = false;
  }
}

async function renameCharacter() {
  const character = inspectedChar.value;
  const name = characterName.value.trim();
  if (!character || !name || name === character.name || busy.value) return;
  notice.value = "";
  errMsg.value = "";
  busy.value = true;
  try {
    const result = await apiRequest(`/api/v1/characters/${character.slug}`, {
      method: "PATCH",
      body: { name },
    });
    myChars.value = myChars.value.map((row) => row.slug === character.slug ? result.character : row);
    if (inspectedChar.value?.slug === character.slug) {
      inspectedChar.value = result.character;
      characterName.value = result.character.name;
    }
    notice.value = `角色名称已改为「${result.character.name}」。`;
  } catch (e: any) {
    errMsg.value = e.message;
  } finally {
    busy.value = false;
  }
}

function goSubmitForChar(slug: string) {
  subForm.value.character_slug = slug;
  tab.value = "submit";
}

async function inspectVoxel(v: any) {
  inspectedVoxel.value = v;
  showInspectedJson.value = false;
  inspectedVoxelData.value = await fetchVoxelJson(v.slug);
}

async function loadStudio(selectCharSlug?: string) {
  const [vRes, aRes] = await Promise.all([apiRequest("/api/v1/voxels"), apiRequest("/api/v1/arenas")]);
  voxels.value = vRes.voxels || [];
  arenas.value = aRes.arenas || [];
  if (voxels.value.length && !createVoxelData.value) {
    charForm.value.voxel_slug = voxels.value[0].slug;
    await loadCreateVoxelData(charForm.value.voxel_slug);
  }
  if (voxels.value.length && !inspectedVoxel.value) {
    await inspectVoxel(voxels.value[0]);
  }
  if (authState.user) {
    const cRes = await apiRequest("/api/v1/characters?mine=1");
    myChars.value = cRes.characters || [];
    if (myChars.value.length) {
      if (!subForm.value.character_slug || !myChars.value.some((c) => c.slug === subForm.value.character_slug)) {
        subForm.value.character_slug = myChars.value[0].slug;
      }
      const targetSlug = selectCharSlug || inspectedChar.value?.slug;
      const found = targetSlug ? myChars.value.find((c) => c.slug === targetSlug) : null;
      if (found) {
        await selectCharacter(found);
      } else if (charRightMode.value !== "create" || !inspectedChar.value) {
        await selectCharacter(myChars.value[0]);
      }
    } else {
      inspectedChar.value = null;
      inspectedCharVoxelData.value = null;
      charRightMode.value = "create";
    }
  } else {
    myChars.value = [];
    inspectedChar.value = null;
  }
  if (arenas.value.length && !subForm.value.code) {
    subForm.value.arena_slug = arenas.value[0].slug;
    await loadStarterForSubmit();
  }
}

async function loadStarterForSubmit() {
  if (!subForm.value.arena_slug) return;
  const res = await apiRequest(`/api/v1/arenas/${subForm.value.arena_slug}/starter`);
  subForm.value.code = res.starter_code || "";
}

async function createCharacter() {
  notice.value = "";
  errMsg.value = "";
  busy.value = true;
  try {
    const res = await apiRequest("/api/v1/characters", { method: "POST", body: charForm.value });
    charForm.value.name = "";
    notice.value = `AI 角色「${res.character.name}」已创建。`;
    await loadStudio(res.character.slug);
  } catch (e: any) {
    errMsg.value = e.message;
  } finally {
    busy.value = false;
  }
}

async function deleteCharacter(c: any) {
  notice.value = "";
  errMsg.value = "";
  busy.value = true;
  try {
    await apiRequest(`/api/v1/characters/${c.slug}`, { method: "DELETE" });
    notice.value = `已删除角色「${c.name}」。`;
    if (inspectedChar.value?.slug === c.slug) {
      inspectedChar.value = null;
      inspectedCharVoxelData.value = null;
    }
    await loadStudio();
  } catch (e: any) {
    errMsg.value = e.message;
  } finally {
    busy.value = false;
  }
}

async function togglePublic(c: any) {
  notice.value = "";
  errMsg.value = "";
  try {
    await apiRequest(`/api/v1/characters/${c.slug}`, {
      method: "PATCH",
      body: { is_model_public: !c.is_model_public },
    });
    await loadStudio(c.slug);
  } catch (e: any) {
    errMsg.value = e.message;
  }
}

async function runDryRun() {
  notice.value = "";
  errMsg.value = "";
  dryRunOutput.value = null;
  busy.value = true;
  try {
    dryRunOutput.value = await apiRequest(`/api/v1/arenas/${subForm.value.arena_slug}/dry-run`, {
      method: "POST",
      body: { code: subForm.value.code, language: subForm.value.language },
    });
  } catch (e: any) {
    errMsg.value = e.message;
    dryRunOutput.value = e.data || null;
  } finally {
    busy.value = false;
  }
}

async function submitBot(jumpAndEval = false) {
  notice.value = "";
  errMsg.value = "";
  busy.value = true;
  try {
    const res = await apiRequest(`/api/v1/arenas/${subForm.value.arena_slug}/submissions`, {
      method: "POST",
      body: {
        character_slug: subForm.value.character_slug,
        language: subForm.value.language,
        code: subForm.value.code,
        notes: subForm.value.notes,
      },
    });
    const clearedMsg = res.cleared_previous_matches ? `（已自动清空旧版 ${res.cleared_previous_matches} 局战绩）` : "";
    notice.value = `提交成功（v${res.submission.version_number}，${res.submission.code_bytes} bytes）${clearedMsg}。`;
    await loadStudio(subForm.value.character_slug);
    if (jumpAndEval) {
      router.push({
        path: `/arenas/${subForm.value.arena_slug}`,
        query: { char: subForm.value.character_slug, autoEval: "1" },
      });
    }
  } catch (e: any) {
    errMsg.value = e.message;
    dryRunOutput.value = e.data || null;
  } finally {
    busy.value = false;
  }
}

function openVoxelUploader() {
  showVoxelUpload.value = !showVoxelUpload.value;
  if (showVoxelUpload.value && !voxelForm.value.jsonText) {
    loadVoxelExample();
  }
}

async function loadVoxelExample() {
  const spec = await apiRequest("/api/v1/agent/voxel-spec");
  voxelForm.value.name = spec.minimal_example.name;
  voxelForm.value.jsonText = JSON.stringify(spec.minimal_example.voxel_data, null, 2);
  tryParseCustomVoxel();
}

function tryParseCustomVoxel() {
  try {
    customPreviewData.value = JSON.parse(voxelForm.value.jsonText);
  } catch {
    // ignore incomplete json while typing
  }
}

async function uploadCustomVoxel() {
  notice.value = "";
  errMsg.value = "";
  busy.value = true;
  try {
    const parsed = JSON.parse(voxelForm.value.jsonText);
    const res = await apiRequest("/api/v1/voxels", {
      method: "POST",
      body: { name: voxelForm.value.name, voxel_data: parsed, is_public: true },
    });
    notice.value = `自定义体素「${res.voxel.name}」上传成功（${res.voxel.voxel_count} 块），已在下方体素库高亮展示。`;
    showVoxelUpload.value = false;
    voxelFilter.value = "all";
    await loadStudio();
    const created = voxels.value.find((v) => v.slug === res.voxel.slug) || res.voxel;
    await inspectVoxel(created);
  } catch (e: any) {
    errMsg.value = e.message;
  } finally {
    busy.value = false;
  }
}

async function deleteVoxel(v: any) {
  notice.value = "";
  errMsg.value = "";
  busy.value = true;
  try {
    await apiRequest(`/api/v1/voxels/${v.slug}`, { method: "DELETE" });
    notice.value = `已删除自定义体素「${v.name}」。`;
    if (inspectedVoxel.value?.slug === v.slug) {
      inspectedVoxel.value = null;
      inspectedVoxelData.value = null;
    }
    await loadStudio();
  } catch (e: any) {
    errMsg.value = e.message;
  } finally {
    busy.value = false;
  }
}

function copySlug(slug: string) {
  navigator.clipboard?.writeText(slug);
  copiedSlug.value = slug;
  setTimeout(() => {
    if (copiedSlug.value === slug) copiedSlug.value = "";
  }, 1500);
}

async function useForNewCharacter(slug: string) {
  charForm.value.voxel_slug = slug;
  await loadCreateVoxelData(slug);
  charRightMode.value = "create";
  tab.value = "characters";
}

watch(() => authState.user?.id, () => loadStudio());
onMounted(async () => {
  await loadStudio();
  await loadVoxelExample();
});
</script>

<style scoped>
.studio-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 380px;
  gap: 48px;
  align-items: start;
}

@media (max-width: 960px) {
  .studio-grid {
    grid-template-columns: 1fr;
  }
}

.upload-section {
  padding-bottom: 36px;
  border-bottom: 1px solid var(--hairline);
}

.row-selected {
  background: var(--accent-tint) !important;
}

.anim-bar {
  margin-top: 12px;
  display: flex;
  justify-content: flex-start;
}

.rename-row {
  display: flex;
  gap: 8px;
  margin-bottom: 16px;
}

.rename-row .input {
  min-width: 0;
}

.rename-row .btn {
  flex-shrink: 0;
}

.voxel-meta-list {
  margin-top: 16px;
}

.meta-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 10px 0;
  border-bottom: 1px solid var(--hairline);
  font-size: 13px;
}

.meta-row span:first-child {
  color: var(--text-secondary);
}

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

.submit-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  align-items: flex-end;
}
</style>
