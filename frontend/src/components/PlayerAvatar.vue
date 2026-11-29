<template>
  <span class="player-avatar" :style="{ '--avatar-size': `${size}px` }" aria-hidden="true">
    <img v-if="src && failedSrc !== src" :src="src" alt="" @error="failedSrc = src" />
    <span v-else class="player-avatar-default"></span>
  </span>
</template>

<script setup lang="ts">
import { ref } from "vue";

withDefaults(defineProps<{ src?: string | null; size?: number }>(), { src: null, size: 32 });
const failedSrc = ref<string | null>(null);
</script>

<style scoped>
.player-avatar {
  display: inline-grid;
  place-items: center;
  position: relative;
  width: var(--avatar-size);
  height: var(--avatar-size);
  flex-shrink: 0;
  overflow: hidden;
  border-radius: 50%;
  background: #e8e9ec;
  vertical-align: middle;
}

.player-avatar img {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.player-avatar-default::before,
.player-avatar-default::after {
  content: "";
  position: absolute;
  background: #9297a1;
  left: 50%;
  transform: translateX(-50%);
}

.player-avatar-default::before {
  top: 20%;
  width: 30%;
  height: 30%;
  border-radius: 50%;
}

.player-avatar-default::after {
  top: 56%;
  width: 56%;
  height: 30%;
  border-radius: 50% 50% 20% 20% / 85% 85% 20% 20%;
}
</style>
