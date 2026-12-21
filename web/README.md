# web/ — 网页端快照（2.0.1）

按线上站点路径直接放置：

- `xiaohaigpt.html` → `/xiaohaigpt`（以及 `/xiaohaigpt.html`）
- `aioffi.html` → `/aioffi`（镜像页，由 `tools/make_aioffi.py` 从主页面生成）
- `xiaohaigptv2/index.html` → `/xiaohaigptv2/`（v2 更新说明）
- `ai/plugin/index.html` → `/ai/plugin/`（插件下载与安装指南，内含 dev35 zip）
- `routemap/index.html` → `/routemap/`（园区线路图；`/routemap?from=R12&to=R03&fit=1` 会重定向到带参地址并高亮起终点）
- `vendor/katex/` → `/vendor/katex/`（KaTeX 本地资源）
- `logo/`、`fonts/` → 站根同名目录

## 依赖与说明

- `/copilot/*` 需反代到后端（`campus-onboarding-copilot serve` 的 8000 端口）；页面中的 `API_BASE` 会自动选择 `/copilot`。
- 站点根还需要 `files.json`、`qa/`、`files/`、`qrcodes.json`、`dates.json` 等内容数据（未包含在本仓库）；后端的 `CAMPUS_SITE_ROOT` 指向该站点根。
- **管理口令已脱敏**：`xiaohaigpt.html` 中 `ADMIN_CODE` 已替换为 `__ADMIN_CODE__`，部署时请改回自己的口令。
- 不包含首页一站通 `index.html` / `admin.html` / `api.php` 与资料库内容，避免把默认口令、用户数据带入公开仓库。
- `routemap/` 的源码/许可证来自 [Zihuanana/CGo-OpenMap-SmallCity](https://github.com/Zihuanana/CGo-OpenMap-SmallCity)，其中 `LICENSE` 原样保留。

## 2.0.1 隐私修复

- 对话列表与正文只保存在浏览器 `localStorage`（`xh_conversations`）；服务端 `/api/conversations*`、`/api/logs*` 已停用。
- 部署时必须让 `campus-onboarding-copilot/`、`aioffi-kb/`、`aioffi-data/` 对 Web 服务器不可读（生产用 root 700）；否则 `data/` 会被直链下载。
