<template>
  <svg
    class="voxel-mark"
    :width="size"
    :height="size"
    viewBox="0 0 32 32"
    fill="none"
    xmlns="http://www.w3.org/2000/svg"
    aria-hidden="true"
  >
    <defs>
      <linearGradient :id="`${uid}-top`" x1="16" y1="3" x2="16" y2="14.5" gradientUnits="userSpaceOnUse">
        <stop offset="0%" stop-color="#3B82F6" />
        <stop offset="100%" stop-color="#6366F1" />
      </linearGradient>
      <linearGradient :id="`${uid}-left`" x1="5" y1="12" x2="15" y2="28" gradientUnits="userSpaceOnUse">
        <stop offset="0%" stop-color="#2563EB" />
        <stop offset="100%" stop-color="#1D4ED8" />
      </linearGradient>
      <linearGradient :id="`${uid}-right`" x1="27" y1="12" x2="17" y2="28" gradientUnits="userSpaceOnUse">
        <stop offset="0%" stop-color="#EC4899" />
        <stop offset="55%" stop-color="#8B5CF6" />
        <stop offset="100%" stop-color="#4F46E5" />
      </linearGradient>
    </defs>

    <!-- Levitating Crown Facet (Anti-gravity floating isometric diamond) -->
    <path
      class="mark-crown"
      d="M14.75 3.62C15.52 3.18 16.48 3.18 17.25 3.62L24.28 7.68C25.08 8.14 25.08 9.29 24.28 9.75L17.25 13.81C16.48 14.25 15.52 14.25 14.75 13.81L7.72 9.75C6.92 9.29 6.92 8.14 7.72 7.68L14.75 3.62Z"
      :fill="`url(#${uid}-top)`"
    />
    <!-- Left Isometric Facet -->
    <path
      d="M5.2 12.82C5.2 11.9 6.2 11.32 7 11.78L13.6 15.6C14.37 16.04 14.85 16.87 14.85 17.76V26.64C14.85 27.56 13.85 28.14 13.05 27.68L6.45 23.86C5.68 23.42 5.2 22.59 5.2 21.7V12.82Z"
      :fill="`url(#${uid}-left)`"
    />
    <!-- Right Isometric Facet -->
    <path
      d="M26.8 12.82C26.8 11.9 25.8 11.32 25 11.78L18.4 15.6C17.63 16.04 17.15 16.87 17.15 17.76V26.64C17.15 27.56 18.15 28.14 18.95 27.68L25.55 23.86C26.32 23.42 26.8 22.59 26.8 21.7V12.82Z"
      :fill="`url(#${uid}-right)`"
    />
  </svg>
</template>

<script setup lang="ts">
withDefaults(
  defineProps<{
    size?: number;
  }>(),
  {
    size: 24,
  }
);
const uid = `vm-${Math.random().toString(36).slice(2, 8)}`;
</script>

<style scoped>
.voxel-mark {
  display: block;
  flex-shrink: 0;
}

.mark-crown {
  transition: transform 260ms cubic-bezier(0.22, 1, 0.36, 1);
}

:global(.brand:hover) .mark-crown,
:global(.hero-brand:hover) .mark-crown {
  transform: translateY(-1.2px);
}
</style>
