<template>
  <div class="app-root">
    <header class="top-nav">
      <div class="top-nav-inner">
        <div class="nav-left">
          <RouterLink to="/" class="brand">Voxel AI Arena</RouterLink>
          <nav class="nav-links">
            <RouterLink to="/" :class="{ active: isArenasActive }">竞技场</RouterLink>
            <RouterLink to="/studio" active-class="active">角色工坊</RouterLink>
            <RouterLink to="/connect" active-class="active">Agent 接入</RouterLink>
            <RouterLink v-if="authState.user?.is_admin" to="/admin" active-class="active">管理台</RouterLink>
          </nav>
        </div>

        <div class="nav-right">
          <template v-if="authState.user">
            <span class="user-badge">
              {{ authState.user.display_name }}
              <span v-if="authState.user.is_admin" class="pill pill--accent">Admin</span>
            </span>
            <button class="btn btn-ghost btn-sm" @click="doLogout">退出</button>
          </template>
          <template v-else>
            <button class="btn btn-primary btn-sm" @click="showAuthModal = true">登录</button>
          </template>
        </div>
      </div>
    </header>

    <main>
      <RouterView />
    </main>

    <div v-if="showAuthModal" class="modal-backdrop" @click.self="showAuthModal = false">
      <div class="modal-panel">
        <div class="section-head" style="margin-bottom: 20px;">
          <h2>{{ authMode === "login" ? "登录" : "注册账号" }}</h2>
          <div class="segmented">
            <button :class="{ active: authMode === 'login' }" @click="authMode = 'login'">登录</button>
            <button :class="{ active: authMode === 'register' }" @click="authMode = 'register'">注册</button>
          </div>
        </div>

        <div v-if="authError" class="banner banner--error">{{ authError }}</div>

        <form class="auth-form" @submit.prevent="submitAuth">
          <div class="field">
            <label>用户名</label>
            <input v-model="username" class="input" placeholder="username" required />
          </div>
          <div v-if="authMode === 'register'" class="field">
            <label>显示昵称</label>
            <input v-model="displayName" class="input" placeholder="可选" />
          </div>
          <div class="field">
            <label>密码</label>
            <input v-model="password" type="password" class="input" placeholder="••••••" required />
          </div>
          <div class="auth-actions">
            <button type="submit" class="btn btn-primary" :disabled="authBusy">
              {{ authBusy ? "处理中…" : authMode === "login" ? "登录" : "创建账号" }}
            </button>
            <button type="button" class="btn btn-ghost" @click="showAuthModal = false">取消</button>
          </div>
        </form>

        <div class="quick-demo">
          <span class="quick-label">快速体验</span>
          <button class="btn btn-sm" @click="quickLogin('admin', 'admin123')">管理员 (admin)</button>
          <button class="btn btn-sm" @click="quickLogin('alice', 'player123')">玩家 (alice)</button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { apiRequest, authState, setAuth } from "./lib/api";

const route = useRoute();
const router = useRouter();
const isArenasActive = computed(() => route.path === "/" || route.path.startsWith("/arenas") || route.path.startsWith("/matches"));

const showAuthModal = ref(false);
const authMode = ref<"login" | "register">("login");
const username = ref("");
const password = ref("");
const displayName = ref("");
const authError = ref("");
const authBusy = ref(false);

async function submitAuth() {
  authError.value = "";
  authBusy.value = true;
  try {
    const endpoint = authMode.value === "login" ? "/api/v1/auth/login" : "/api/v1/auth/register";
    const body =
      authMode.value === "login"
        ? { username: username.value, password: password.value }
        : { username: username.value, password: password.value, display_name: displayName.value };
    const data = await apiRequest(endpoint, { method: "POST", body });
    setAuth(data.token, data.user);
    showAuthModal.value = false;
    username.value = "";
    password.value = "";
  } catch (e: any) {
    authError.value = e.message || "认证失败";
  } finally {
    authBusy.value = false;
  }
}

async function quickLogin(u: string, p: string) {
  username.value = u;
  password.value = p;
  authMode.value = "login";
  await submitAuth();
}

async function doLogout() {
  try {
    await apiRequest("/api/v1/auth/logout", { method: "POST" });
  } catch {}
  setAuth(null, null);
  if (route.path.startsWith("/admin")) {
    router.push("/");
  }
}
</script>

<style scoped>
.top-nav {
  position: sticky;
  top: 0;
  z-index: 40;
  background: rgba(255, 255, 255, 0.94);
  backdrop-filter: blur(8px);
  border-bottom: 1px solid var(--hairline);
}

.top-nav-inner {
  max-width: 1360px;
  margin: 0 auto;
  padding: 0 32px;
  height: 60px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 24px;
}

.nav-left {
  display: flex;
  align-items: center;
  gap: 40px;
}

.brand {
  font-size: 16px;
  font-weight: 600;
  letter-spacing: -0.02em;
  color: var(--text);
  white-space: nowrap;
  flex-shrink: 0;
}

.nav-links {
  display: flex;
  align-items: center;
  gap: 24px;
  flex-shrink: 0;
}

.nav-links a {
  font-size: 14px;
  font-weight: 500;
  color: var(--text-secondary);
  white-space: nowrap;
  transition: color 150ms ease-out;
}

.nav-links a:hover,
.nav-links a.active {
  color: var(--text);
}

.nav-right {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-shrink: 0;
}

.user-badge {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  font-weight: 500;
  color: var(--text);
  white-space: nowrap;
}

.auth-form {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.auth-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 8px;
}

.quick-demo {
  margin-top: 24px;
  padding-top: 20px;
  border-top: 1px solid var(--hairline);
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.quick-label {
  font-size: 12px;
  color: var(--text-secondary);
  margin-right: 4px;
}
</style>
