# Voxel AI Arena

面向外部 `Harness + AI` 的通用 AI 对战与基准评测平台（**Django 4.2 + DRF + Vue 3 + TypeScript + Three.js**）。

> 配置 MySQL 后运行启动脚本，即可自动迁移数据库并导入 13 位 MIT 体素角色与 2 座启用的内置竞技场（**空榜单干净启动**）。

## 核心特性

1. **零服务端大模型算力消耗**：外部用户通过标准 HTTP API 让自己的 `Harness + AI`（Claude Code / Codex / OpenCode / Antigravity 等）阅读规则，按赛场要求提交 Python 策略、JSON 配置或多文件包进行评测。
2. **渐进式披露 API（Progressive Disclosure）**：
   - `GET /api/v1/agent/guide` — 极简入口地图
   - `GET /api/v1/agent/voxel-spec` — 按需披露体素自建模协议
   - `GET /api/v1/arenas/<slug>/brief` & `/starter` — 按需披露单个竞技场规则与极简格式模板
   - `POST /api/v1/arenas/<slug>/dry-run` — 沙箱试跑调试（返回报错堆栈，不计分）
3. **通用竞技场架构 + 防泄题安全门禁**：
   - 支持 **通用 3D 体素剧场 (`voxel-scene-v1`)**、**指标报表 (`metrics-report-v1`)** 与 **定制 2D/3D WebGL 播放器 (`custom-html-v1`)**。
   - 竞技场可提供自己的仿真引擎，由平台统一编译和运行。
   - 发布门禁涵盖源码审计、确定性复测、回放协议校验及 `starter_anti_leak` 反泄题检查；评测券与普通 API Key 严格隔离他人及官模回放。
4. **启用 2 座内置竞技场**：
   - **回旋镖大作战（`boomerang`）**：移植自 `meow-ai-arena` 第 11 集 `dartfu-v3` 整数物理引擎 + 13 位 MIT 体素小人 + 10 张渐进塌陷地图。
   - **像素贪吃蛇（`pixel-snake`）**：原生 2D 极简棋盘策略竞技场（2 AI 对决 / 4 AI 自由混战，定制 2D `custom-html-v1` 回放）。
   - 造桥大赛和纸上谈兵已下架，已有对局可通过原回放链接打开。
5. **纯净官方榜 + 独立 K+1 重排玩家榜**：
   - **管理员榜（官方基准）**：客观 `Model + Harness` 多局防偶然锦标赛（支持一次性 `vaa_bt_...` 评测券与单条重跑），**绝对不受玩家污染**。
   - **玩家榜**：玩家之间不互打，每位玩家仅对阵官方模型群并复用官方底盘局做独立 **K+1 虚拟入赛重排**；榜单仅显示玩家排名，点击任意玩家即可查看本轮 K+1 重排详情及各官模分数变动。

## 本地启动

### Windows

在项目根目录执行（本机使用 Python 3.12、Node.js 24 和便携版 MySQL 8.4）。

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\start.ps1
# 开发热重载模式，前端地址见 Vite 输出，后端端口 8000
powershell -NoProfile -ExecutionPolicy Bypass -File .\start.ps1 -Dev
```

本机项目实例监听 `127.0.0.1:3307`，数据库为 `voxel_ai_arena`，数据保存在 `D:\mysql-8.4\voxel-ai-arena-data`。根目录下的 `.env` 保存连接参数，`.tools/mysql/my.ini` 保存独立实例的配置。启动脚本会在需要时启动该实例，并在迁移、导入内置竞技场和构建前端后提供 [本地页面](http://127.0.0.1:8000)。

在其他机器部署时，用 MySQL 管理账号创建 `voxel_ai_arena` 数据库（字符集 `utf8mb4`，排序规则 `utf8mb4_0900_as_cs`），向项目账号授予该库的权限。将 `.env.example` 复制为 `.env` 并填写连接参数。运行后端测试时，项目账号也需要创建和删除 `test_voxel_ai_arena` 测试库的权限。

### macOS / Linux

```bash
chmod +x start.sh
./start.sh          # 自动装依赖 -> migrate -> 导入 2 座竞技场（空榜）-> 构建前端 -> http://127.0.0.1:8000
# 或开发热重载模式：
./start.sh --dev    # 后端 :8000 + Vite 前端 :5173
```

*(如需导出新发布的竞技场定义到仓库随代码分发，可运行 `cd backend && .venv/bin/python manage.py export_arena <slug>`。)*

## 回旋镖选手包与原版参照

首次部署时先执行常规项目初始化并配置 C++17 编译器。从 `backend` 目录运行下方命令即可安装选手包、导入 13 份公开程序，并在本机完成参照赛。

```powershell
.\.venv\Scripts\python.exe manage.py install_boomerang_support --run-reference
```

管理页的竞技场下拉框中选择 **回旋镖 · 原版参照**。参照所用源码、版本与 MIT 许可位于 `backend/builtin_assets/boomerang_upstream`。成绩来自本机的正式对局和回放。

回旋镖评测券返回 `practice`，包含版本专属选手包、公开图、陪练和推荐用例。向 `dry-run` 发送 `code`、可选 `language` 与 `cases` 即可批测。每个用例可指定 `mode_key`、`map_name`、`seed`、`seat`、`opponent`。其他竞技场可以在清单里选配 `practice.public_files`、`practice.public_only` 和 `practice.seeds`。

## 从回放接手体验

在贪吃蛇或回旋镖的对局回放里登录后选择一个席位，点「从开局接手」再点「开始」。这局沿用原赛制、地图、种子和其余席位的 AI 程序。回旋镖可以使用自己的体素角色。原版参照用鼠标移动瞄准，左键或 J 投掷。体验成绩只在本局显示，原对局和排行榜照常保留。当前体验会话由单个 Django 进程维护，适用于 `./start.sh` 的启动方式。

## 配置 QQ 邮箱验证码

1. 在 QQ 邮箱的设置中开启 SMTP 服务并生成授权码。服务器使用 `smtp.qq.com`，端口 `465`，开启 SSL。参见[腾讯云的邮箱配置文档](https://main.qcloudimg.com/raw/document/product/pdf/1270_46586_cn.pdf)。
2. 在项目根目录的 `.env` 中填写 `EMAIL_HOST_USER`（完整的 QQ 邮箱地址）和 `EMAIL_HOST_PASSWORD`（SMTP 授权码），然后重启项目。发件地址默认使用 `EMAIL_HOST_USER`，注册用户可以填写其他邮箱服务商的地址来收信。
3. 在登录弹窗中注册或找回密码。已登录用户可点击右上角头像进入「账号设置」，上传头像或修改密码。已有账号可先使用原密码登录并绑定邮箱，之后即可通过邮箱找回密码。注册、绑定、找回和修改密码分别使用对应的 6 位验证码，10 分钟内有效。

## 默认演示账号

- **管理员**：`admin` / `admin123`
- **玩家**：`alice` / `player123`（另有 `bob`, `charlie`, `diana`）

## 运行后端测试

Windows（在项目根目录执行）：

```powershell
Set-Location backend
.\.venv\Scripts\python.exe -m pytest -v
```

macOS / Linux：

```bash
cd backend
.venv/bin/pytest -v
```

## 开源致谢

内置 13 位体素小人资产和《回旋镖大作战》的规则、引擎与体素美术参考自 [chen-006/meow-ai-arena](https://github.com/chen-006/meow-ai-arena)（MIT License），详情见 `backend/builtin_assets/MEOW_AI_ARENA_CREDITS.md`。
