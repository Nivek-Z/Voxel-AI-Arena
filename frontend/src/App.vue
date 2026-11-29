<template>
  <div class="app-root">
    <header class="top-nav">
      <div class="top-nav-inner">
        <div class="nav-left">
          <RouterLink to="/" class="brand">
            <VoxelMark :size="22" />
            <span>Voxel AI Arena</span>
          </RouterLink>
          <nav class="nav-links">
            <RouterLink to="/" :class="{ active: isArenasActive }">竞技场</RouterLink>
            <RouterLink to="/matches" :class="{ active: isMatchesActive }">对局回放</RouterLink>
            <RouterLink to="/studio" active-class="active">角色工坊</RouterLink>
            <RouterLink to="/connect" active-class="active">Agent 接入</RouterLink>
            <RouterLink v-if="authState.user?.is_admin" to="/admin" active-class="active">管理台</RouterLink>
          </nav>
        </div>

        <div class="nav-right">
          <template v-if="authState.user">
            <button class="user-badge btn btn-ghost btn-sm" aria-label="账号设置" @click="accountDialog = 'account'">
              <PlayerAvatar :src="authState.user.avatar_url" :size="28" />
              {{ authState.user.display_name }}
              <span v-if="authState.user.is_admin" class="pill pill--accent">Admin</span>
            </button>
            <button class="btn btn-ghost btn-sm" @click="doLogout">退出</button>
          </template>
          <template v-else>
            <RouterLink to="/connect" class="btn btn-sm nav-secondary-cta">接入指南</RouterLink>
            <button class="btn btn-primary btn-sm" @click="accountDialog = 'auth'">登录</button>
          </template>
        </div>
      </div>
    </header>

    <main class="app-main">
      <RouterView />
    </main>

    <AccountDialog v-if="accountDialog" :open-account="accountDialog === 'account'" @close="accountDialog = null" />
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { apiRequest, authState, setAuth } from "./lib/api";
import AccountDialog from "./components/AccountDialog.vue";
import PlayerAvatar from "./components/PlayerAvatar.vue";
import VoxelMark from "./components/VoxelMark.vue";

const route = useRoute();
const router = useRouter();
const isArenasActive = computed(() => route.path === "/" || route.path.startsWith("/arenas"));
const isMatchesActive = computed(() => route.path.startsWith("/matches"));

const accountDialog = ref<"auth" | "account" | null>(null);
watch([() => route.query.account, () => authState.ready], ([account, ready]) => {
  if (account === "password" && ready) {
    accountDialog.value = "account";
    const query = { ...route.query };
    delete query.account;
    void router.replace({ query });
  }
}, { immediate: true });

async function doLogout() {
  try {
    await apiRequest("/api/v1/auth/logout", { method: "POST" });
  } catch {}
  accountDialog.value = null;
  setAuth(null, null);
  if (route.path.startsWith("/admin")) {
    router.push("/");
  }
}
</script>

<style scoped>
.app-root {
  min-height: 100vh;
  display: flex;
  flex-direction: column;
}

.app-main {
  flex: 1;
}

.top-nav {
  position: sticky;
  top: 0;
  z-index: 50;
  background: rgba(255, 255, 255, 0.86);
  backdrop-filter: blur(8px);
  border-bottom: 1px solid var(--hairline);
}

.top-nav-inner {
  max-width: 1400px;
  margin: 0 auto;
  padding: 0 36px;
  height: 56px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 24px;
}

@media (max-width: 768px) {
  .top-nav-inner {
    padding: 0 18px;
  }
  .nav-secondary-cta {
    display: none;
  }
}

.nav-left {
  display: flex;
  align-items: center;
  gap: 28px;
}

.brand {
  display: inline-flex;
  align-items: center;
  gap: 9px;
  font-family: var(--font-display);
  font-size: 16px;
  font-weight: 500;
  letter-spacing: -0.02em;
  color: var(--text);
  white-space: nowrap;
  flex-shrink: 0;
}

.nav-links {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
}

.nav-links a {
  display: inline-flex;
  align-items: center;
  height: 34px;
  padding: 0 14px;
  border-radius: var(--radius-pill);
  font-size: 14px;
  font-weight: 450;
  color: var(--text-secondary);
  white-space: nowrap;
  transition: color 150ms ease-out, background-color 150ms ease-out;
}

.nav-links a:hover {
  color: var(--text);
  background: rgba(183, 191, 217, 0.18);
}

.nav-links a.active {
  color: var(--text);
  font-weight: 500;
  background: rgba(183, 191, 217, 0.14);
}

.nav-right {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-shrink: 0;
}

.user-badge {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 13.5px;
  font-weight: 500;
  color: var(--text);
  white-space: nowrap;
}

</style>
