# DESIGN.md — Voxel AI Arena Frontend Design System

This specification governs all non-3D user interface pages in **Voxel AI Arena** (Arena Lobby, Arena Detail & Dual Leaderboards, Character & Voxel Studio, Replay Controls & Sidebar, Agent Connect & Admin Console). It implements Zachary Zhang's 5-module minimalist design system so the interface stays crisp, calm, and structured, making the colorful 3D voxel arena viewport the single visual hero.

---

## Module 1: Layout and Information Hierarchy

1. **No boxes inside boxes**: Never nest bordered cards inside other bordered cards. A container may hold structured rows, lists, or tables separated by whitespace or a single hairline (`1px solid #EBEBEB`), never stacked boxed shells.
2. **No explanatory clutter**: Do not put taglines, decorative subtitles, marketing blurbs, or "helpful description paragraphs" beneath headings. Let titles, metrics, and labels speak directly.
3. **Spacing over dividers**: Establish hierarchy through alignment, scale, and generous whitespace rather than heavy borders, boxes, or divider soup.
4. **Flat top-level navigation**: Exactly one horizontal top navigation bar with 4–5 flat links (`Arenas`, `Studio`, `Connect`, `Admin` when admin). Zero multi-level dropdown menus.

---

## Module 2: Visuals, Color, and Whitespace

1. **Aesthetic baseline**: Apple-inspired quiet utility — crisp light neutral canvas, calm precision, zero visual noise.
2. **90/10 Color Ratio**:
   - **90% Neutral**:
     - Page canvas: `#FFFFFF`
     - Subtle surface (inputs, inactive pills, table hover, recessed stage chrome): `#F7F7F8`
     - Hairline border: `#E8E8EC`
     - Primary text: `#181818`
     - Secondary text: `#6A6A6A`
     - Muted metadata: `#9A9AA0`
   - **10% Single Accent**:
     - Accent ink / primary CTA: `#0F62FE` (hover `#004CE0`, subtle tint `#EEF4FF`)
     - Semantic status dots/badges only where strictly informative (Success `#16803C`, Warning `#B45309`, Danger `#DC2626`) — soft muted fills, never neon.
3. **Strict Prohibitions**:
   - NO saturated gradients anywhere in UI chrome.
   - NO neon glows, glassmorphism blur stacks, or heavy drop shadows (at most `0 1px 2px rgba(0,0,0,0.04)` on floating modals).
   - NO dark cyberpunk clichés for the app shell (the 3D voxel theater canvas itself uses a clean sky/theme backdrop from the arena's visual theme).
4. **1.5× Generous Whitespace**:
   - Page horizontal padding: `32px` (max width `1200px` centered; Replay Theater may expand to `1360px`).
   - Vertical section gap: `48px`.
   - Component internal padding: `24px` (not cramped `12px`).
   - Table row height: `56px` minimum with clean vertical alignment.

---

## Module 3: Typography, Grid, and Icons

1. **Font Stack**: Single clean sans-serif family (`Inter`, `-apple-system`, `BlinkMacSystemFont`, `"PingFang SC"`, `"Noto Sans SC"`, `sans-serif`) + crisp monospace (`"JetBrains Mono"`, `ui-monospace`, `SFMono-Regular`, `monospace`) strictly for code, API endpoints, seeds, and tabular ratings.
2. **Type Scale & Weight**:
   - Page title (`H1`): `28px`, weight `600`, tracking `-0.02em`, `#181818`.
   - Section heading (`H2`): `18px`, weight `600`, tracking `-0.01em`, `#181818`.
   - Body / table primary: `14px`–`15px`, weight `400` or `500`, `#181818`.
   - Secondary metadata: `13px`, weight `400`, `#6A6A6A`.
   - Numeric ratings, ranks, timestamps: always `font-variant-numeric: tabular-nums`.
3. **4px Spacing Grid**: Every spacing, padding, gap, and radius value is a strict multiple of `4px` (`4, 8, 12, 16, 20, 24, 32, 48, 64`). Border radius tokens: `8px` (inputs/buttons), `12px` (surfaces/viewport), `9999px` (pills).
4. **Icons**: Minimal `16px` stroke icons (`1.5px` stroke width), monochrome `#6A6A6A` or `#181818`, used sparingly only when adding immediate scannability.

---

## Module 4: Interactive States and Feedback

1. **Single Primary CTA per Section**: Each view or logical section has at most one solid accent button (`#0F62FE`). Secondary actions use neutral ghost/outline styling (`#F7F7F8` or `1px solid #E8E8EC`).
2. **Deterministic Transitions**: `transition: background-color 150ms ease-out, border-color 150ms ease-out, color 150ms ease-out, opacity 150ms ease-out`. Never use bouncy scale transforms or layout-shifting hover states.
3. **Clear Active & Loading States**:
   - Tabs (e.g. `Player Leaderboard` / `Admin Benchmark`, `1v1` / `4P FFA` / `Overall`) use a crisp bottom underline or clean segmented pill track on `#F7F7F8` with `#FFFFFF` active pill.
   - Async actions (random PK, challenge benchmark, dry-run, rerun) display inline calm loading feedback and never freeze the UI.

---

## Module 5: Component Boundaries & Structural Consistency

1. **Maximum Container Variety**: Only 3 structural surface patterns across the entire application:
   - **Flat Section** (transparent background, whitespace-separated, optional top hairline).
   - **Clean Table / List** (full-width horizontal rows with `1px solid #EBEBEB` bottom border, subtle `#FAFAFB` row hover).
   - **Recessed Stage / Preview Frame** (`#F7F7F8` surface with `1px solid #E8E8EC`, `12px` radius) exclusively for 3D voxel canvases and copyable API/code blocks.
2. **Consistent Alignment**: Left-align all headings, labels, and tables. Right-align numeric columns (rating, matches, win rate, kills, actions). Never mix centered and left-aligned blocks arbitrarily within the same page.
3. **3D Voxel Theater Exception**: Inside the Three.js `<canvas>` viewport, arenas render rich themed 3D voxel worlds (terrain, collapsing tiles, animated articulated voxel avatars, projectiles, particles). All controls *around* the canvas strictly obey Modules 1–5.
