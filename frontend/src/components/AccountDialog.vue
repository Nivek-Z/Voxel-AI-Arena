<template>
  <div class="modal-backdrop" @click.self="close" @keydown.esc="close">
    <div class="modal-panel" role="dialog" aria-modal="true" aria-labelledby="account-title">
      <div class="section-head account-head">
        <h2 id="account-title">{{ titles[mode] }}</h2>
        <button type="button" class="btn btn-ghost btn-sm" :disabled="busy || sending" @click="close">关闭</button>
      </div>

      <div v-if="mode === 'login' || mode === 'register'" class="segmented account-tabs">
        <button :class="{ active: mode === 'login' }" :disabled="busy || sending" @click="switchMode('login')">登录</button>
        <button :class="{ active: mode === 'register' }" :disabled="busy || sending" @click="switchMode('register')">注册</button>
      </div>

      <div v-if="notice" class="banner banner--success" role="status">{{ notice }}</div>
      <div v-if="error" class="banner banner--error" role="alert">{{ error }}</div>

      <div v-if="mode === 'account' && authState.user" class="account-form">
        <div class="avatar-settings">
          <PlayerAvatar :src="authState.user.avatar_url" :size="68" />
          <div>
            <div class="account-user">{{ authState.user.display_name }}</div>
            <div class="account-hint">{{ authState.user.email || '尚未绑定验证邮箱' }}</div>
          </div>
        </div>
        <input ref="avatarInput" type="file" accept="image/jpeg,image/png,image/webp" hidden @change="uploadAvatar" />
        <div class="account-actions">
          <button class="btn btn-sm" :disabled="busy" @click="avatarInput?.click()">
            {{ busy ? '上传中…' : '上传头像' }}
          </button>
          <button v-if="authState.user.email" class="btn btn-sm" :disabled="busy" @click="switchMode('change')">修改密码</button>
          <button v-else class="btn btn-sm" :disabled="busy" @click="switchMode('bind')">绑定邮箱</button>
        </div>
        <p class="account-hint">头像会显示在玩家榜，支持 JPG、PNG、WebP，最大 2 MB。</p>
      </div>

      <form v-else class="account-form" @submit.prevent="submit">
        <div v-if="mode === 'login' || mode === 'register'" class="field">
          <label for="auth-username">用户名</label>
          <input id="auth-username" v-model.trim="username" class="input" autocomplete="username" :maxlength="mode === 'register' ? 32 : undefined" required />
        </div>
        <div v-if="mode === 'register'" class="field">
          <label for="auth-display-name">显示昵称</label>
          <input id="auth-display-name" v-model.trim="displayName" class="input" placeholder="可选" maxlength="64" />
        </div>
        <div v-if="needsEmail" class="field">
          <label for="auth-email">邮箱</label>
          <input id="auth-email" ref="emailInput" v-model.trim="email" type="email" class="input" autocomplete="email" maxlength="254" required />
        </div>
        <p v-if="mode === 'change'" class="account-hint">验证码将发送至 {{ authState.user?.email }}。</p>
        <div v-if="needsCurrentPassword" class="field">
          <label for="auth-current-password">当前密码</label>
          <input id="auth-current-password" v-model="currentPassword" type="password" class="input" autocomplete="current-password" required />
        </div>
        <div v-if="purpose" class="field">
          <label for="auth-code">邮箱验证码</label>
          <div class="code-row">
            <input id="auth-code" v-model.trim="code" class="input" inputmode="numeric" autocomplete="one-time-code" pattern="[0-9]{6}" maxlength="6" placeholder="6 位验证码" required />
            <button type="button" class="btn btn-sm" :disabled="busy || sending || resendSeconds > 0" @click="sendCode">
              {{ sending ? '发送中…' : resendSeconds > 0 ? `${resendSeconds} 秒后重发` : '发送验证码' }}
            </button>
          </div>
        </div>
        <div v-if="mode !== 'bind'" class="field">
          <label for="auth-password">{{ mode === 'reset' || mode === 'change' ? '新密码' : '密码' }}</label>
          <input id="auth-password" v-model="password" type="password" class="input" :autocomplete="mode === 'login' ? 'current-password' : 'new-password'" :minlength="mode === 'login' ? undefined : 8" :maxlength="mode === 'login' ? undefined : 128" :placeholder="mode === 'login' ? undefined : '至少 8 个字符'" required />
        </div>
        <div class="account-actions">
          <button type="submit" class="btn btn-primary" :disabled="busy || sending">{{ busy ? '处理中…' : titles[mode] }}</button>
          <button v-if="mode === 'login'" type="button" class="btn btn-ghost" :disabled="busy" @click="switchMode('reset')">忘记密码？</button>
          <button v-else-if="mode === 'reset'" type="button" class="btn btn-ghost" :disabled="busy || sending" @click="switchMode('login')">返回登录</button>
          <button v-else-if="mode === 'bind' || mode === 'change'" type="button" class="btn btn-ghost" :disabled="busy || sending" @click="switchMode('account')">返回账号设置</button>
        </div>
      </form>

      <div v-if="mode === 'login'" class="quick-demo">
        <span class="account-hint">快速体验</span>
        <button class="btn btn-sm" :disabled="busy" @click="quickLogin('admin', 'admin123')">管理员</button>
        <button class="btn btn-sm" :disabled="busy" @click="quickLogin('alice', 'player123')">玩家</button>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onUnmounted, ref } from "vue";
import { apiRequest, authState, setAuth, type AuthUser } from "../lib/api";
import PlayerAvatar from "./PlayerAvatar.vue";

const props = defineProps<{ openAccount: boolean }>();
const emit = defineEmits<{ close: [] }>();
const titles = {
  login: "登录", register: "创建账号", reset: "重置密码", account: "账号设置", bind: "绑定邮箱", change: "修改密码",
};
type Mode = keyof typeof titles;

const mode = ref<Mode>(authState.user ? "account" : "login");
const username = ref("");
const displayName = ref("");
const email = ref("");
const password = ref("");
const currentPassword = ref("");
const code = ref("");
const busy = ref(false);
const sending = ref(false);
const notice = ref("");
const error = ref("");
const emailInput = ref<HTMLInputElement | null>(null);
const avatarInput = ref<HTMLInputElement | null>(null);

const purpose = computed(() => ({ register: "register", reset: "reset_password", change: "change_password", bind: "bind_email", account: "", login: "" })[mode.value]);
const needsEmail = computed(() => mode.value === "register" || mode.value === "reset" || mode.value === "bind");
const needsCurrentPassword = computed(() => mode.value === "change" || mode.value === "bind");
const codeKey = computed(() => `${purpose.value}:${(needsEmail.value ? email.value : authState.user?.email || "").toLowerCase()}`);
const resendAt = ref<Record<string, number>>({});
const now = ref(Date.now());
const timer = window.setInterval(() => { now.value = Date.now(); }, 1000);
onUnmounted(() => window.clearInterval(timer));
const resendSeconds = computed(() => Math.max(0, Math.ceil(((resendAt.value[codeKey.value] || 0) - now.value) / 1000)));

function close() {
  if (!busy.value && !sending.value) emit("close");
}

function switchMode(next: Mode) {
  mode.value = next;
  password.value = "";
  currentPassword.value = "";
  code.value = "";
  error.value = "";
  notice.value = "";
}

async function sendCode() {
  if (needsEmail.value && !emailInput.value?.reportValidity()) return;
  const key = codeKey.value;
  error.value = "";
  notice.value = "";
  sending.value = true;
  try {
    await apiRequest("/api/v1/auth/email-code", {
      method: "POST",
      body: { purpose: purpose.value, ...(needsEmail.value ? { email: email.value } : {}) },
    });
    now.value = Date.now();
    resendAt.value[key] = now.value + 60_000;
    notice.value = mode.value === "reset" ? "如果该邮箱已绑定账号，你将收到验证码。" : "验证码已发送，请查收邮件。";
  } catch (e: any) {
    error.value = e.message || "验证码发送失败。";
  } finally {
    sending.value = false;
  }
}

async function submit() {
  if (busy.value || sending.value || mode.value === "account") return;
  error.value = "";
  notice.value = "";
  busy.value = true;
  try {
    const paths = { login: "login", register: "register", reset: "password/reset", change: "password/change", bind: "email/bind" };
    const body = {
      ...(mode.value !== "bind" ? { password: password.value } : {}),
      ...(mode.value === "login" || mode.value === "register" ? { username: username.value } : {}),
      ...(mode.value === "register" ? { display_name: displayName.value } : {}),
      ...(needsEmail.value ? { email: email.value } : {}),
      ...(needsCurrentPassword.value ? { current_password: currentPassword.value } : {}),
      ...(purpose.value ? { code: code.value } : {}),
    };
    const result = await apiRequest(`/api/v1/auth/${paths[mode.value]}`, { method: "POST", body });
    if (mode.value === "reset" || mode.value === "change") {
      if (mode.value === "change") setAuth(null, null);
      switchMode("login");
      notice.value = "密码已更新，请使用新密码登录。";
    } else if (mode.value === "bind") {
      authState.user = result.user;
      switchMode("account");
      notice.value = "邮箱已绑定。";
    } else {
      setAuth(result.token, result.user);
      if (props.openAccount) switchMode("account");
      else emit("close");
    }
  } catch (e: any) {
    error.value = e.message || "操作失败。";
  } finally {
    busy.value = false;
  }
}

async function uploadAvatar(event: Event) {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0];
  input.value = "";
  if (!file) return;
  error.value = "";
  notice.value = "";
  if (file.size > 2 * 1024 * 1024) {
    error.value = "头像文件不能超过 2 MB。";
    return;
  }

  busy.value = true;
  try {
    const body = new FormData();
    body.append("avatar", file);
    const result = await apiRequest<Pick<AuthUser, "avatar_url">>("/api/v1/auth/avatar", { method: "POST", body });
    if (authState.user) authState.user.avatar_url = result.avatar_url;
    notice.value = "头像已更新。";
  } catch (e: any) {
    error.value = e.message || "头像上传失败。";
  } finally {
    busy.value = false;
  }
}

function quickLogin(user: string, demoPassword: string) {
  username.value = user;
  password.value = demoPassword;
  void submit();
}
</script>

<style scoped>
.account-head { margin-bottom: 18px; }
.account-tabs, .banner { margin-bottom: 16px; }
.account-form { display: flex; flex-direction: column; gap: 16px; }
.account-actions, .avatar-settings, .code-row, .quick-demo { display: flex; align-items: center; gap: 10px; }
.account-actions, .quick-demo { flex-wrap: wrap; }
.account-user { font-size: 16px; font-weight: 600; }
.account-hint { color: var(--text-secondary); font-size: 13px; margin: 0; overflow-wrap: anywhere; }
.code-row .input { min-width: 0; }
.code-row .btn { flex-shrink: 0; }
.quick-demo { margin-top: 22px; padding-top: 16px; border-top: 1px solid var(--hairline); }
</style>
