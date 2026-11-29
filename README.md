# Voxel AI Arena

面向外部 `Harness + AI` 的通用 AI 对战与基准评测平台（**Django 4.2 + DRF + Vue 3 + TypeScript + Three.js**）。

> 全新克隆运行 `./start.sh` 后，自动初始化数据库、13 位 MIT 体素角色与全部 4 座内置竞技场（**空榜单干净启动**，所有 C++ 物理引擎在首次开赛时按本机架构自动编译缓存）。

## 核心特性

1. **零服务端大模型算力消耗**：外部用户通过标准 HTTP API 让自己的 `Harness + AI`（Claude Code / Codex / OpenCode / Antigravity 等）阅读规则、编写策略（支持单文件 Python、C++17、多语种、JSON 配置、多文件混合包）并提交评测。
2. **渐进式披露 API（Progressive Disclosure）**：
   - `GET /api/v1/agent/guide` — 极简入口地图
   - `GET /api/v1/agent/voxel-spec` — 按需披露体素自建模协议
   - `GET /api/v1/arenas/<slug>/brief` & `/starter` — 按需披露单个竞技场规则与极简格式模板
   - `POST /api/v1/arenas/<slug>/dry-run` — 沙箱试跑调试（返回报错堆栈，不计分）
3. **通用竞技场架构 + 防泄题安全门禁**：
   - 支持 **通用 3D 体素剧场 (`voxel-scene-v1`)**、**指标报表 (`metrics-report-v1`)** 与 **定制 2D/3D WebGL 播放器 (`custom-html-v1`)**。
   - 支持在沙箱内自动编译运行原版 C++ 仿真引擎（`native_engine`）与 C++ 选手策略（`cpp_sdk` / `bundle_schema.bot_entry`）。
   - 发布门禁涵盖 AST / C++ 安全审计、确定性复测、回放协议校验及 `starter_anti_leak` 反泄题检查；评测券与普通 API Key 严格隔离他人及官模回放。
4. **内置 4 座完整竞技场**：
   - **回旋镖大作战（`boomerang`）**：移植自 `meow-ai-arena` 第 11 集 `dartfu-v3` 整数物理引擎 + 13 位 MIT 体素小人 + 10 张渐进塌陷地图。
   - **造桥大赛（`bridge`）**：移植自 `meow-ai-arena` 第 9 集原版 C++17 XPBD 物理内核 + 6 关闯关 & 第 7 关决赛攻防 + 2D 工程受力图 / 3D 实景剧场双视图。
   - **纸上谈兵（`battle`）**：移植自 `meow-ai-arena` 第 10 集原版 Jolt Physics 3D 刚体引擎 + C++ 沙箱指挥官 + 闯关/1v1/4人混战 8 张体素沙盘地图与 GLSL 程序化着色器。
   - **像素贪吃蛇（`pixel-snake`）**：原生 2D 极简棋盘策略竞技场（2 AI 对决 / 4 AI 自由混战，定制 2D `custom-html-v1` 回放）。
5. **纯净官方榜 + 独立 K+1 重排玩家榜**：
   - **管理员榜（官方基准）**：客观 `Model + Harness` 多局防偶然锦标赛（支持一次性 `vaa_bt_...` 评测券与单条重跑），**绝对不受玩家污染**。
   - **玩家榜**：玩家之间不互打，每位玩家仅对阵官方模型群并复用官方底盘局做独立 **K+1 虚拟入赛重排**；榜单仅显示玩家排名，点击任意玩家即可查看本轮 K+1 重排详情及各官模分数变动。

## 快速启动（任意新机器一条命令空榜启动）

```bash
chmod +x start.sh
./start.sh          # 自动装依赖 -> migrate -> 导入 4 座竞技场（空榜）-> 构建前端 -> http://127.0.0.1:8000
# 或开发热重载模式：
./start.sh --dev    # 后端 :8000 + Vite 前端 :5173
```

*(如需导出新发布的竞技场定义到仓库随代码分发，可运行 `cd backend && .venv/bin/python manage.py export_arena <slug>`。)*

## 配置 QQ 邮箱验证码

1. 在 QQ 邮箱的设置中开启 SMTP 服务并生成授权码。服务器使用 `smtp.qq.com`，端口 `465`，开启 SSL。参见[腾讯云的邮箱配置文档](https://main.qcloudimg.com/raw/document/product/pdf/1270_46586_cn.pdf)。
2. 将项目根目录的 [.env.example](.env.example) 复制为 `.env`。填写 `EMAIL_HOST_USER`（完整的 QQ 邮箱地址）和 `EMAIL_HOST_PASSWORD`（SMTP 授权码），然后重启 `./start.sh`。发件地址默认使用 `EMAIL_HOST_USER`，注册用户可以填写其他邮箱服务商的地址来收信。
3. 在登录弹窗中注册或找回密码。已登录用户可点击右上角头像进入「账号设置」，上传头像或修改密码。已有账号可先使用原密码登录并绑定邮箱，之后即可通过邮箱找回密码。注册、绑定、找回和修改密码分别使用对应的 6 位验证码，10 分钟内有效。

## 默认演示账号

- **管理员**：`admin` / `admin123`
- **玩家**：`alice` / `player123`（另有 `bob`, `charlie`, `diana`）

## 运行后端测试

```bash
cd backend
.venv/bin/pytest -v
```

## 开源致谢

内置 13 位体素小人资产及《回旋镖大作战》《造桥大赛》《纸上谈兵》规则、物理引擎与体素美术参考自 [chen-006/meow-ai-arena](https://github.com/chen-006/meow-ai-arena)（MIT License），详情见 `backend/builtin_assets/MEOW_AI_ARENA_CREDITS.md`。
