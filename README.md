# XiaohaiGPT v2

中国传媒大学海南国际学院「小海 GPT」v2 的全套源码：**网页端 + 检索增强问答后端 + 浏览器侧边栏扩展 + 园区线路图**。

- 网页端：<https://hic.zihuanana.top/xiaohaigpt>（镜像站 `/aioffi`）
- v2 更新说明：<https://hic.zihuanana.top/xiaohaigptv2/>
- 浏览器插件下载与安装指南：<https://hic.zihuanana.top/ai/plugin/>

> 本文档对应 **2026-12-21 上线快照**：网页端 `2.0.1`、浏览器扩展 `2.0.0`。
> 代码按现状开源归档，部分历史测试与文档仍在从 1.5 迁移，详见文末「已知情况」。

## 仓库结构

```
web/                          网页端（部署到站点根的静态文件）
  xiaohaigpt.html             主问答页（含高德导航卡、摆渡车线路图、思考折叠、语音、图片输入等）
  aioffi.html                 官方演示镜像页（由 tools/make_aioffi.py 生成）
  xiaohaigptv2/               v2 更新说明页（线上路径 /xiaohaigptv2/）
  ai/plugin/                  浏览器插件下载与安装指南（含 2.0.0 安装包）
  routemap/                   园区公共交通线路图（CGo OpenMap 运行时，独立页）
  vendor/katex/               KaTeX 本地资源
  logo/ · fonts/              页面使用的 Logo 与字体
campus-onboarding-copilot/    后端：FastAPI 服务 + 检索 + 导航 + 图片理解 + 页面上下文 …
  src/campus_copilot/         后端源码（约 39 个模块）
  config/                     校园地标 / 摆渡车线路 / 线路图接口等配置
  tests/                      测试（部分为 1.5 时期契约测试，见「已知情况」）
  docs/ · contract.md         接口与知识模型文档
extension/                    Manifest V3 浏览器侧边栏扩展（Edge / Chrome）
  manifest.json · popup.* · background.js · bridge_own_api.js
  README.md                   扩展变更记录与使用说明（2.0.0）
  xiaohaigpt-extension-v2.0.0.zip
```

## v2 主要能力

- **问答**：站内知识库检索增强（RAG），支持思维链折叠、流式输出、引用溯源、置信度与拒答提示、原生联网搜索。
- **公众号全量语料（2019–2026）**：`data/wechat_articles.jsonl` 覆盖 819 行 CSV（2019-03-22 ～ 2026-12-09；716 篇有可用正文，41 篇图片海报仅有标题）。检索用中英文关键词 bigram + IDF（含四位年份 token）；关键词无命中时，由 deepseek-flash 协助把问句拆成 3–8 个检索词、逐词匹配（`CAMPUS_WECHAT_LLM_SEARCH=0` 可关）；命中推文正文作为证据，交给 LLM 组织回答并标注出处。
- **校园导航**：`navigation` 字段返回步行 / 骑行 / 驾车 / 打车 / 摆渡车方案；地图全部使用**高德地图**嵌入；北/百度旧链接已迁移为高德。
- **园区摆渡车线路图**：导航卡内直接内嵌 `/routemap?from=<站id>&to=<站id>&fit=1`，起点站绿环、终点站红环，并用图例标出「起点 · 1号食堂 / 终点 · 中传专享楼」；可放大到弹窗或新标签打开，线路文字版折叠保留。19:00 后园区内仍保留摆渡车 tab（标记「不在服务时段」，线路图照常可看）。
- **历史对话迁移**：旧导航记录里的百度链接 / 1 号食堂旧麦当劳坐标会在本地数据迁移脚本里对齐到当前 `campus_nav.json`。
- **长对话优化**：导航 iframe 用 IntersectionObserver 懒加载（进视口才加载、滚离释放），避免多张高德地图同时加载造成空白。
- **浏览器扩展 2.0.0**：Side Panel 网页感知（DOM/HTML/元素结构）、畅课 DDL 与教务考试本机待办、三源聚合、Aula 适配、GFM 表格、语音等；**强制自带 API（BYOK）**——设置里必须填写自己的 OpenAI 兼容 Base URL / API Key / 模型名，不再消耗作者后端额度。网页版默认走本站后端；在插件里填了自带 API 后，网页版也会经扩展后台代理改走你的 API。
- **文档 / 公式 / 图片**：LaTeX 公式渲染；用户上传图片可进入视觉理解；Word / Markdown 导出等依赖默认后端的能力在 BYOK 模式下停用。
- **隐私 / 本机对话（2.0.1）**：登录页只发送网址与标题；对话列表与正文只保存在**当前浏览器 localStorage**（`xh_conversations`，最多 30 段），不上传、不跨设备、不共用；服务端已停用 `/api/conversations*` 与 `/api/logs*`，不再写 `data/conversations.json` / `data/logs`。待办只存本机；本仓库不包含任何线上对话数据。

## 快速开始

### 1. 后端（`campus-onboarding-copilot/`）

需要 Python 3.9+（线上用 3.11）。

```bash
cd campus-onboarding-copilot
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e .
cp .env.example .env.local
# 必填：CAMPUS_LLM_PROVIDER / CAMPUS_LLM_API_KEY / CAMPUS_LLM_BASE_URL / CAMPUS_LLM_MODEL
# 推荐 v2 开关（不写时默认开启，但 .env 里 CAMPUS_LLM_TIMEOUT 建议 90）：
# CAMPUS_LLM_TIMEOUT=90  CAMPUS_LLM_THINKING=1  CAMPUS_LLM_STREAM=1
# CAMPUS_TITLE_ENABLED=1  CAMPUS_DEEPSEEK_WEB_TOOLS=1  CAMPUS_ASR_ENABLED=1  CAMPUS_TTS_ENABLED=1

# 指向包含 files.json / qa/ / files/ / qrcodes.json 的站点根目录；本仓库不含这些内容数据
export CAMPUS_SITE_ROOT=/path/to/site-root
export CAMPUS_DATA_DIR=/path/to/data-dir      # 运行数据（索引、缓存等）会写到这里
PYTHONPATH=src python -m campus_copilot.cli build --force
PYTHONPATH=src python -m campus_copilot.cli serve --host 127.0.0.1 --port 8000
```

- 线上 nginx 将 `/copilot/` 反代到 `127.0.0.1:8000`（镜像站 `/aioffi/copilot/` 到 `:8001`，环境文件 `.env.official`，语料根 `aioffi-kb`、数据目录 `aioffi-data`）。
- 知识库语料（`qa/*.md`、`files/`、`files.json`、`qrcodes.json`、`dates.json`）涉及站内内容与版权，未放入本仓库；请向作者获取或自行配置 `CAMPUS_SITE_ROOT`。
- 校园导航坐标/线路在 `config/campus_nav.json`、`config/campus_places.json`、`config/campus_routes.json`；`config/campus_map.json` 是旧版线路图接口，当前网页端直接使用 `/routemap`。

### 2. 网页端

`web/` 是站点根的静态文件，按线上路径放置即可：

| 线上路径 | 文件 |
|---|---|
| `/xiaohaigpt` → `/xiaohaigpt.html` | `web/xiaohaigpt.html` |
| `/aioffi` | `web/aioffi.html` |
| `/xiaohaigptv2/` | `web/xiaohaigptv2/index.html` |
| `/ai/plugin/` | `web/ai/plugin/index.html`（含 zip 安装包） |
| `/routemap/` | `web/routemap/index.html` |

- `web/xiaohaigpt.html` 的接口基址是 `/copilot`（nginx 反代到后端），页面里也保留了 `/api/...` 相对路径兼容。
- 页面所需 `/vendor/katex`、`logo/`、`fonts/`、`/routemap/...` 均在 `web/` 下；`/routemap?from=R12&to=R03&fit=1` 支持起点/终点站高亮与窄屏适配。
- 部署前请把 `web/xiaohaigpt.html` 里的隐藏管理口令占位 `__ADMIN_CODE__` 改成你自己的口令（公开仓库已脱敏，**不包含原口令**）。
- 本仓库的 `web/` 不包含首页一站通（`index.html` / `admin.html` / `api.php`）与资料库，以免把管理默认口令、用户数据带到公开仓库。

### 3. 浏览器扩展（`extension/`）

```text
edge://extensions → 打开「开发人员模式」→ 加载解压缩的扩展 → 选择 extension/ 目录
```

- **2.0.0 起必须自带 API**：打开侧边栏 → 齿轮设置 →「自带 API（必填）」→ 填 Base URL（例如 `https://api.deepseek.com`）、API Key、模型名（例如 `deepseek-chat`）→「保存自带 API」。
- 支持 OpenAI 兼容接口（DeepSeek / OpenAI 等）。Key 只保存在本机 `chrome.storage.local`，只发送给你填写的接口。
- BYOK 模式下停用：依赖默认后端的 PDF 全文、页面截图、Word / Markdown 导出、对话列表同步；页面 HTML/文字/控件结构读取、问答、畅课待办与教务考试识别仍可用。
- 详见 `extension/README.md`（含开发变更与测试记录）。

## 已知情况 / 未完成项（2026-12-21 核对）

- **对话仅本机保存（2.0.1 隐私修复）**：对话列表/正文存入浏览器 `localStorage`；`/api/conversations*`、`/api/logs*` 已停用；服务端不写 `data/conversations.json` / `data/logs`。换浏览器、无痕窗口或清空站点数据后看不到旧对话；服务端也无法跨设备恢复。
- **旧对话不会迁移**：2.0.0 及更早的服务器端会话与日志已归档移出生产，新的 2.0.1 从本机开始记录。
- **公众号全量语料（2026-12-21 晚更新）**：CSV 819 行全部尝试抓取并入库（716 篇可用正文 ≈ 98 万字）。41 篇为纯图片海报（仅标题）；8 篇正文 <40 字；**41 篇已删除/临时链接失效，无法恢复正文**（标题/日期保留；名单见部署记录 `deleted_targets.json`）；2 条同 URL 重复行已去重标记。旧 507 篇的可用文本为其中 68 篇补全了兜底内容。全部 819 行在 JSONL 中；检索只使用 `usable=true` 的 716 篇。
- **考试功能仍是「预留」状态**：教务只抓「未完成考试」，当前页面显示 0 条（`note: 考试还没出`）；等教务发布未完成考试后同一路径会展开明细，无需改代码。
- **历史测试未全部迁移**：`tests/test_navigation.py`（50 项）、`tests/test_conversations.py`（7 项）、`tests/test_chat_images.py`（3 项）、`tests/test_wechat_articles.py`（51 项）通过；`test_frontend.py` 等 1.5 时期的前端契约测试与 v2 页面不一致（14 fail / 6 errors），尚未同步。
- **旧版 `/api/campus-map` 占位接口**仍保留作旧环境回退（`config/campus_map.json` 的 `enabled=false`）；当前网页端优先走 `/routemap`。
- `routemap/` 运行时的完整工程与编辑器在独立仓库 [Zihuanana/CGo-OpenMap-SmallCity](https://github.com/Zihuanana/CGo-OpenMap-SmallCity)（其 `LICENSE` 随 `web/routemap/` 保留）。
- 本仓库不包含线上运行数据：`data/conversations.json`、`data/logs/`、`data/index/`、`data/wechat_articles.jsonl` 等；也不包含 `.env.local` / `.env.official` / API Key。
- 站内隐私与内容条目（如旧备份文件访问、joke.md 等）尚未在本仓库范围内处理。

## 开发与测试

```bash
cd campus-onboarding-copilot
PYTHONPATH=src python -m unittest discover -s tests -p 'test_navigation.py'
PYTHONPATH=src python -m unittest discover -s tests -p 'test_conversations.py'
PYTHONPATH=src python -m unittest discover -s tests -p 'test_chat_images.py'
```

- 导航测试覆盖：高德 URL 编码（BD-09→GCJ-02）、步行/骑行/驾车/打车链接、摆渡车站名映射（34 个地名）、跨城参数、自定义坐标等。
- 前端验证工具在开发时使用 `tools/shot.mjs` 的 CDP 无头截图（未随本仓库发布）。
- 线上部署脚本、备份、回滚记录见作者本地 `AGENTS.md` / 部署 README（未随本仓库发布）。

## 版本与更新摘要

| 组件 | 版本 | 说明 |
|---|---|---|
| 网页端 `xiaohaigpt.html` / `aioffi.html` | `2.0.1` | 2.0.0 的基础上升级：对话只保存在当前浏览器 localStorage，服务端不再储存/暴露全站会话与日志 |
| 网页端更新说明 `xiaohaigptv2/` | `1.0.5` | 12-21 上线状态、线路图与高德导航说明、本机对话说明 |
| 插件下载页 `ai/plugin/` | `1.0.2` | 2.0.0 安装包、BYOK 必填说明与隐私文案更新 |
| 浏览器扩展 | `2.0.0` | 强制自带 API（BYOK）、网页端共享自带 API、GFM 表格、Aula 适配、三源待办、考试预留 |
| 后端 | v2 2.0.1 + 全量公众号语料（2026-12-21 晚） | 思考/流式/联网/ASR/TTS/图片输入/导航/线路图接口；接受客户端 `history`，不再落盘对话；819 行公众号全量入库 + LLM 协助关键词检索 |

## 许可与致谢

- 本仓库**尚未声明开源许可证**；版权归作者与贡献者所有。如需复用代码或内容，请先联系作者（GitHub [@Zihuanana](https://github.com/Zihuanana)）。
- 第三方组件：KaTeX（MIT）、Google Sans Flex / Oppo Sans（各自授权）、CGo OpenMap（见 `web/routemap/LICENSE`）等；品牌 Logo 与站内内容版权归各自权利人。
- 感谢 DeepSeek Harness 与参与 XiaohaiGPT v2 开发的协作者。
