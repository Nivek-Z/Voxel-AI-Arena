<template>
  <section class="takeover" aria-label="接手体验">
    <div v-if="!session" class="takeover-toolbar">
      <h2>接手体验</h2>
      <template v-if="authState.user">
        <label v-if="options.seats.length > 1" class="takeover-field">
          接手席位
          <select v-model="seat" class="select" :disabled="starting">
            <option v-for="entry in options.seats" :key="entry.seat" :value="entry.seat">{{ entry.name }}</option>
          </select>
        </label>
        <label v-if="characterChoices.length" class="takeover-field">
          体素角色
          <select v-model="characterSlug" class="select" :disabled="starting">
            <option value="">沿用原局角色</option>
            <option v-for="character in characterChoices" :key="character.slug" :value="character.slug">{{ character.name }}</option>
          </select>
        </label>
        <button class="btn btn-primary btn-sm" :disabled="starting" @click="start">
          {{ starting ? '准备中…' : '从开局接手' }}
        </button>
      </template>
      <span v-else class="takeover-hint">登录后可以接手一个席位。</span>
    </div>

    <p v-if="!session" class="takeover-hint">沿用原局的地图和对手，体验结果不计入榜单。</p>
    <div v-if="error" class="banner banner--error" role="alert">{{ error }}</div>

    <template v-if="session">
      <div class="takeover-toolbar">
        <h2>接手体验</h2>
        <span class="pill pill--accent">{{ session.roster[session.seat] }}</span>
        <button v-if="!finished && !error" class="btn btn-sm" @click="togglePause">
          {{ paused ? (sequence ? '继续' : '开始') : '暂停' }}
        </button>
        <button class="btn btn-sm" @click="exit">返回原回放</button>
      </div>
      <div v-if="finished" class="banner banner--success" role="status">
        {{ result?.summary || '体验结束' }}
        <span v-if="result?.ranks?.[session.seat]"> · 第 {{ result.ranks[session.seat] }} 名</span>
      </div>
      <p class="takeover-hint">
        {{ controlsHint }}
      </p>
      <div
        ref="playArea"
        class="takeover-play-area"
        :class="{ 'takeover-play-area--pointer': pointerAiming }"
        tabindex="0"
        aria-label="游戏操作区"
        @keydown="onKeyDown"
        @keyup="onKeyUp"
        @blur="clearInput"
        @pointermove="updatePointerAim"
        @pointerleave="pointerAim = null"
        @pointerdown="onPointerDown"
      >
        <SnakeExperienceBoard
          v-if="isSnake && frame"
          :size="session.world.width"
          :seat="session.seat"
          :colors="snakeColors"
          :frame="frame"
        />
        <VoxelReplayTheater
          v-else-if="liveReplay"
          ref="theater"
          :replay="liveReplay"
          :voxel-models="session.voxel_models"
          :aim-guide="aimGuide"
          live
        />
      </div>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from "vue";
import { apiRequest, authState } from "../lib/api";
import { throwAim, type GroundPoint } from "../lib/boomerangAim";
import VoxelReplayTheater from "./VoxelReplayTheater.vue";
import SnakeExperienceBoard from "./SnakeExperienceBoard.vue";

const props = defineProps<{
  matchId: number;
  options: {
    arena: "boomerang" | "boomerang-reference" | "pixel-snake";
    aim_mode?: "pointer";
    seats: { seat: number; name: string; color: string }[];
  };
}>();
const emit = defineEmits<{ active: [value: boolean] }>();
const isSnake = computed(() => props.options.arena === "pixel-snake");
const pointerAiming = computed(() => props.options.aim_mode === "pointer");
const controlsHint = computed(() => {
  if (isSnake.value) return "方向键或 WASD 转向。蛇头有白点的是你。";
  if (pointerAiming.value) return "方向键或 WASD 移动。移动鼠标瞄准，左键或 J 投掷，K 近战，空格冲刺，E 召回。";
  return "方向键或 WASD 移动并瞄准，J 投掷，K 近战，空格冲刺，E 召回。";
});
const seat = ref(props.options.seats[0].seat);
const characterSlug = ref("");
const characterChoices = ref<{ slug: string; name: string }[]>([]);
const starting = ref(false);
const paused = ref(false);
const error = ref("");
const finished = ref(false);
const result = ref<{ summary?: string; ranks?: number[] } | null>(null);
const session = shallowRef<any>(null);
const frame = shallowRef<any>(null);
const liveReplay = ref<any>(null);
const playArea = ref<HTMLDivElement | null>(null);
const theater = ref<InstanceType<typeof VoxelReplayTheater> | null>(null);
const pointerAim = shallowRef<GroundPoint | null>(null);
const aimGuide = computed(() => {
  if (!pointerAiming.value) return undefined;
  return session.value && pointerAim.value && !finished.value
    ? { seat: session.value.seat, target: pointerAim.value }
    : null;
});
const snakeColors = ["#2559B8", "#BD304B", "#24835C", "#9A6317"];

const directions = new Map([
  ["arrowup", "U"], ["w", "U"], ["arrowright", "R"], ["d", "R"],
  ["arrowdown", "D"], ["s", "D"], ["arrowleft", "L"], ["a", "L"],
]);
const actions = new Map([["j", 1], ["k", 2], [" ", 3], ["e", 4]]);
const keys = new Set<string>();
let pendingDirection = "";
let pendingAction = 0;
let pendingThrowTarget: GroundPoint | null = null;
let tappedDirection = "";
let aimX = 1000;
let aimY = 0;
let sequence = 0;
let timer: ReturnType<typeof setTimeout> | undefined;
let disposed = false;
let advancing = false;
let pendingClose: Promise<unknown> | undefined;

watch(() => authState.user?.id, async (userId) => {
  characterChoices.value = [];
  characterSlug.value = "";
  if (!userId || isSnake.value) return;
  try {
    const data = await apiRequest("/api/v1/characters?mine=1");
    if (authState.user?.id === userId) characterChoices.value = data.characters || [];
  } catch {
    // The original seat's voxel is always available as the default.
  }
}, { immediate: true });

function clearInput() {
  keys.clear();
  pendingDirection = "";
  pendingAction = 0;
  pendingThrowTarget = null;
  tappedDirection = "";
}

function onKeyDown(event: KeyboardEvent) {
  const key = event.key.toLowerCase();
  const direction = directions.get(key);
  const action = isSnake.value ? undefined : actions.get(key);
  if (!direction && !action) return;
  event.preventDefault();
  if (paused.value || finished.value || event.repeat) return;
  if (direction) {
    keys.add(key);
    if (isSnake.value) pendingDirection = direction;
    else tappedDirection = direction;
  }
  if (action === 1 && pointerAiming.value) queueThrow(pointerAim.value);
  else if (action) pendingAction = action;
}

function updatePointerAim(event: PointerEvent) {
  if (pointerAiming.value) {
    pointerAim.value = theater.value?.groundPointAt(event.clientX, event.clientY) ?? null;
  }
}

function queueThrow(target: GroundPoint | null) {
  if (!target) return;
  pendingThrowTarget = target;
  pendingAction = 1;
}

function onPointerDown(event: PointerEvent) {
  if (!pointerAiming.value || event.button !== 0) return;
  updatePointerAim(event);
  if (!pointerAim.value) return;
  event.preventDefault();
  playArea.value?.focus({ preventScroll: true });
  if (!paused.value && !finished.value && !error.value) queueThrow(pointerAim.value);
}

function onKeyUp(event: KeyboardEvent) {
  keys.delete(event.key.toLowerCase());
}

function readInput() {
  if (isSnake.value) {
    const direction = pendingDirection;
    pendingDirection = "";
    return { direction };
  }
  const movement = new Set([...keys].map((key) => directions.get(key)));
  if (!movement.size && tappedDirection) movement.add(tappedDirection);
  tappedDirection = "";
  const x = (Number(movement.has("R")) - Number(movement.has("L"))) * 1000;
  const y = (Number(movement.has("D")) - Number(movement.has("U"))) * 1000;
  if (x || y) [aimX, aimY] = [x, y];
  const action = pendingAction;
  const target = pendingThrowTarget;
  pendingAction = 0;
  pendingThrowTarget = null;
  if (action === 1 && pointerAiming.value) {
    const player = frame.value?.actors?.find((actor: { seat: number }) => actor.seat === session.value?.seat);
    const aim = player?.alive && target ? throwAim(player, target) : null;
    if (aim) return { x, y, action, ...aim };
    return { x, y, action: 0, aim_x: aimX, aim_y: aimY };
  }
  return { x, y, action, aim_x: aimX, aim_y: aimY };
}

function pause() {
  paused.value = true;
  clearTimeout(timer);
  clearInput();
}

function togglePause() {
  if (paused.value) {
    paused.value = false;
    playArea.value?.focus();
    void advance();
  } else {
    pause();
  }
}

async function advance() {
  const current = session.value;
  if (!current || advancing || paused.value || finished.value || error.value) return;
  advancing = true;
  const startedAt = performance.now();
  try {
    const next = await apiRequest(`/api/v1/replay-takeovers/${current.id}`, {
      method: "POST",
      body: { step: sequence, input: readInput() },
    });
    if (session.value !== current) return;
    sequence = next.step;
    frame.value = next.frame;
    liveReplay.value?.frames.push(next.frame);
    finished.value = next.done;
    result.value = next.result || null;
  } catch (e: any) {
    if (session.value === current) error.value = e.message || "体验中断";
  } finally {
    advancing = false;
    if (session.value && !paused.value && !finished.value && !error.value) {
      const period = 1000 / session.value.tick_rate;
      timer = setTimeout(advance, Math.max(0, period - (performance.now() - startedAt)));
    }
  }
}

function closeSession(id: string) {
  return apiRequest(`/api/v1/replay-takeovers/${id}`, { method: "DELETE", keepalive: true }).catch(() => {});
}

async function start() {
  starting.value = true;
  error.value = "";
  try {
    if (pendingClose) await pendingClose;
    if (disposed) return;
    const opened = await apiRequest(`/api/v1/matches/${props.matchId}/takeover`, {
      method: "POST",
      body: { seat: seat.value, ...(characterSlug.value ? { character_slug: characterSlug.value } : {}) },
    });
    if (disposed) {
      void closeSession(opened.id);
      return;
    }
    session.value = opened;
    sequence = opened.step;
    frame.value = opened.frame;
    aimX = 1000;
    aimY = 0;
    pointerAim.value = null;
    finished.value = false;
    result.value = null;
    paused.value = true;
    if (!isSnake.value) {
      liveReplay.value = { ...opened, world: { ...opened.world, default_camera: "top" }, frames: [opened.frame] };
    }
    emit("active", true);
    await nextTick();
    playArea.value?.focus();
  } catch (e: any) {
    error.value = e.message || "无法开始体验";
  } finally {
    starting.value = false;
  }
}

function exit() {
  pause();
  if (session.value && !finished.value) pendingClose = closeSession(session.value.id);
  session.value = null;
  frame.value = null;
  liveReplay.value = null;
  pointerAim.value = null;
  error.value = "";
  emit("active", false);
}

function pauseOnBlur() {
  if (session.value) pause();
}

onMounted(() => {
  window.addEventListener("blur", pauseOnBlur);
  window.addEventListener("pagehide", exit);
});
onBeforeUnmount(() => {
  window.removeEventListener("blur", pauseOnBlur);
  window.removeEventListener("pagehide", exit);
  disposed = true;
  exit();
});
</script>

<style scoped>
.takeover { margin-bottom: 24px; padding: 18px; border: 1px solid var(--hairline); border-radius: 12px; }
.takeover-toolbar { display: flex; align-items: center; flex-wrap: wrap; gap: 12px; }
.takeover-toolbar h2 { font-size: 17px; margin-right: 6px; }
.takeover-field { display: flex; align-items: center; gap: 8px; color: var(--text-secondary); font-size: 13px; }
.takeover-field .select { width: auto; min-width: 140px; max-width: 240px; }
.takeover-hint { color: var(--text-secondary); font-size: 13px; margin: 8px 0 0; }
.takeover-play-area { margin-top: 12px; border-radius: 10px; }
.takeover-play-area--pointer { cursor: crosshair; }
.takeover-play-area:focus-visible { outline: 2px solid var(--accent); outline-offset: 4px; }
.takeover .banner { margin-top: 12px; }
</style>
