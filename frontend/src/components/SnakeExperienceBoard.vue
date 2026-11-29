<template>
  <canvas
    ref="canvas"
    :width="size * cellSize"
    :height="size * cellSize"
    class="snake-board"
    role="img"
    aria-label="贪吃蛇对局棋盘"
  ></canvas>
</template>

<script setup lang="ts">
import { ref, watchEffect } from "vue";

type Point = [number, number];
const props = defineProps<{
  size: number;
  seat: number;
  colors: string[];
  frame: { food: Point | null; bodies: Point[][] };
}>();
const canvas = ref<HTMLCanvasElement | null>(null);
const cellSize = 20;

watchEffect(() => {
  const ctx = canvas.value?.getContext("2d");
  if (!ctx) return;
  const side = props.size * cellSize;
  ctx.fillStyle = "#ffffff";
  ctx.fillRect(0, 0, side, side);
  ctx.strokeStyle = "#e7eaf0";
  ctx.beginPath();
  for (let k = 1; k < props.size; k++) {
    const edge = k * cellSize + 0.5;
    ctx.moveTo(edge, 0);
    ctx.lineTo(edge, side);
    ctx.moveTo(0, edge);
    ctx.lineTo(side, edge);
  }
  ctx.stroke();

  if (props.frame.food) {
    const [x, y] = props.frame.food;
    ctx.fillStyle = "#17212d";
    ctx.fillRect(x * cellSize + 5, y * cellSize + 5, 10, 10);
  }
  props.frame.bodies.forEach((body, seat) => {
    ctx.fillStyle = props.colors[seat] || "#17212d";
    body.forEach(([x, y], index) => {
      ctx.fillRect(x * cellSize + 1, y * cellSize + 1, cellSize - 2, cellSize - 2);
      if (index === 0 && seat === props.seat) {
        ctx.fillStyle = "#ffffff";
        ctx.fillRect(x * cellSize + 7, y * cellSize + 7, 6, 6);
        ctx.fillStyle = props.colors[seat] || "#17212d";
      }
    });
  });
}, { flush: "post" });
</script>

<style scoped>
.snake-board {
  display: block;
  width: min(100%, 540px);
  height: auto;
  margin: 0 auto;
  border: 1px solid var(--hairline);
  border-radius: 10px;
}
</style>
