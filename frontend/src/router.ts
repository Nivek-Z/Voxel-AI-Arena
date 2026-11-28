import { createRouter, createWebHistory } from "vue-router";
import ArenasView from "./views/ArenasView.vue";
import ArenaDetailView from "./views/ArenaDetailView.vue";
import MatchesView from "./views/MatchesView.vue";
import ReplayTheaterView from "./views/ReplayTheaterView.vue";
import StudioView from "./views/StudioView.vue";
import ConnectView from "./views/ConnectView.vue";
import AdminView from "./views/AdminView.vue";

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: "/", name: "arenas", component: ArenasView },
    { path: "/arenas/:slug", name: "arena-detail", component: ArenaDetailView },
    { path: "/matches", name: "matches", component: MatchesView },
    { path: "/matches/:id", name: "match-replay", component: ReplayTheaterView },
    { path: "/admin/drafts/:versionId/preview", name: "draft-preview", component: ReplayTheaterView },
    { path: "/studio", name: "studio", component: StudioView },
    { path: "/connect", name: "connect", component: ConnectView },
    { path: "/admin", name: "admin", component: AdminView },
  ],
  scrollBehavior() {
    return { top: 0 };
  },
});
