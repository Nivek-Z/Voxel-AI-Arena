<template>
  <svg
    :width="size"
    :height="size"
    viewBox="0 0 28 28"
    fill="none"
    xmlns="http://www.w3.org/2000/svg"
    aria-hidden="true"
  >
    <defs>
      <linearGradient :id="gradId" x1="4" y1="4" x2="24" y2="24" gradientUnits="userSpaceOnUse">
        <stop offset="0%" stop-color="#3279F9" />
        <stop offset="52%" stop-color="#7A6CF6" />
        <stop offset="100%" stop-color="#EA586A" />
      </linearGradient>
    </defs>
    <!-- Minimal abstract voxel crest: open geometric prism with luminous spectral facet -->
    <path
      d="M14 3.5L23 8.7V19.1L14 24.3L5 19.1V8.7L14 3.5Z"
      :stroke="`url(#${gradId})`"
      stroke-width="2"
      stroke-linejoin="round"
    />
    <path
      d="M14 13.9L22.5 9M14 13.9L5.5 9M14 13.9V23.8"
      :stroke="`url(#${gradId})`"
      stroke-width="1.6"
      stroke-linecap="round"
      opacity="0.72"
    />
    <circle cx="14" cy="13.9" r="2.2" fill="#121317" />
  </svg>
</template>

<script setup lang="ts">
withDefaults(
  defineProps<{
    size?: number;
  }>(),
  {
    size: 22,
  }
);
const gradId = `vaa-prism-${Math.random().toString(36).slice(2, 8)}`;
</script>
