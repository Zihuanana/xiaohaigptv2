# XiaohaiGPT 网页助手 · v2.0.0dev35

Chrome / Edge **Manifest V3 侧边栏（Side Panel）** 扩展：让 XiaohaiGPT「看懂」你当前打开的网页并给出操作指引；还能把畅课的 DDL、本科教务的考试安排一键整理成本机待办。

- **侧边栏常驻**：点击工具栏图标在浏览器右侧打开 Side Panel，切换网页时面板不关闭；支持 320px 到宽屏自适应。
- **直接读 DOM**：不再只靠 `innerText`——同一注入函数里还会抓**清洗后的 HTML 快照**（≤12000 字符）与**结构化控件清单**（链接 / 按钮 / 输入框 / 标题，≤200 条），让回答能说出「点哪个按钮、填哪个框」。
- **网页感知问答**：流式展示思考过程与回答，支持多轮、思考折叠、引用来源、低置信度提醒、联网提示。
- **登录页隐私保护**：识别到登录页时只发送网址与标题，**text / selection / html / elements 全部置空**，并在面板里明确提示「不会采集你的任何个人信息」。
- **本地待办**：`/api/extract/deadlines` 识别出的 DDL / 考试存在 `chrome.storage.local`，绝不上传服务器；带倒计时、完成勾选、来源链接、去重、清空；工具栏徽标显示未完成数量。
- **默认连接本机预览后端** `http://127.0.0.1:8799`，设置里可改成线上 `https://hic.zihuanana.top/copilot`，带测试连接。**扩展内不含任何 API Key**。

| 网页感知问答（侧栏 420×860 视口） | DDL / 考试待办 |
| --- | --- |
| ![网页感知问答](screenshots/01-chat.png) | ![DDL 待办](screenshots/02-todos.png) |
| **登录页隐私保护** | **设置 & 隐私说明** |
| ![登录页](screenshots/03-login.png) | ![设置](screenshots/04-settings.png) |

> 截图说明：使用本地测试夹具页（模拟畅课 URL）＋ 本机预览后端 8799 生成，用来展示真实界面与真实回答；没有使用真实登录态（见「已知限制」）。截图视口 420×860 模拟侧边栏。

### v2.0.0dev35 变更（相对 dev34）—— 正式版强制自带 API（BYOK）+ 网页版共享自带 API

- 用户 2026-12-20 18:41：「正式发的时候，强行要求填API，不要用我的。网页版就默认我的API，然后如果在插件侧填了API，那就用他的。」
- `OWN_API_REQUIRED = true`（popup.js 常量，改成 false 可回退 dev34 的「默认后端 + 可选自带 API」模式）：
  - 设置弹窗隐藏原「XiaohaiGPT API 地址 / 保存并测试连接 / 恢复默认」块（#legacyApiBlock）；「自带 API（可选）」→「（必填）」；
    勾选框强制 checked + disabled；未配置时打开侧栏 700ms 后自动 openSettings，connDot 变橙「未配置自带 API」，页脚「未配置自带 API」；
    `sendQuery` / `extract` 直接 toast 并 openSettings；`normalizeOwnApi` 在 required 时只要有 base 就 enabled=true。
  - 不再用默认后端：checkHealthSilent 不探 /api/health；`fetchConversations` / `syncCurrentConversationFromServer` / `ensurePagePdfText` /
    `fetchPagePdf` / `exportAnswerAsDoc` / `xhDebugLog` / `loadConversationIntoSidebar` 全部在 `OWN_API_REQUIRED || isOwnApiOn()` 时短路；
    `refreshJiaowuSource` 未配置直接 return ok:false「需要先在设置里填自己的 API」。
- 网页版共享（xiaohaigpt.html：本任务改动标 dev25，最终 about-ver 是并行 dev26 的 2.0.0dev26 —— routemap 与 BYOK 共存）：
  - 新增 `extension/bridge_own_api.js`：content script 读 chrome.storage.local.xh_own_api → `window.postMessage({type:'xh-own-api', config})`（storage.onChanged 重发）。
    manifest.content_scripts.matches: `*://*/xiaohaigpt*`, `*://*/copilot/xiaohaigpt*`, `https://hic.zihuanana.top/ai*`,
    `http://127.0.0.1:8799/ai*`, `http://localhost:8799/ai*`（**不**包含 aioffi）。
  - ⚠️ 网页直接 fetch 第三方 API 会被 CORS 拦（第一版在 mock 上就是「自带 API 调用失败：Failed to fetch」）。所以改为**扩展后台代理**：
    页面 postMessage `{type:'xh-own-api-chat', id, req:{url,headers,payload}}` → content script `chrome.runtime.connect({name:'xh-own-api-chat'})`
    → background.js `chrome.runtime.onConnect` 用扩展的 host_permissions fetch → `port.postMessage({type:'delta'|'json'|'error'|'done'})`
    → content script → 页面 `{type:'xh-own-api-chat-event', id, ev}` → `ownApiBridgeChat()` Promise 收流；页面断开 port 时 background abort。
  - xiaohaigpt.html：`OWN_API` / ownApiUsable / ownApiEndpoint / ownApiSystemPrompt / ownApiMessages / ownApiBridgeChat + requestOwnApiChat（改走 bridge）；
    `ask()` 里 ownApiUsable → requestOwnApiChat，否则原 /api/chat/stream + /api/chat 回退；`ownApiMark` 把 health bar 设为「自带 API · 模型」；
    checkModelHealth / applyModelCheck 在 BYOK 时不探 /api/model/check，并且探活请求返回期间 BYOK 配置到了也不会把「自带 API」标签冲掉。
    没装扩展 / 没填 → OWN_API=null → 网页版仍走默认 /copilot 后端。
  - 网页版 `.about-ver`：本任务先改到 dev25，随后并行的 dev26「/routemap 园区公共交通线路图」改动把它改成 **2.0.0dev26**（文件里 dev26 的代码都在，BYOK 也都在）；`python tools\make_aioffi.py` 已重生成 aioffi.html（dev26；aioffi 无 content script → 仍走作者后端）。
  - 实测（mock 8765）：dev35 侧栏保存 mock → 「你好，dev35 测试」→ mock 回复 OK；网页版健康条「自带 API · mock-model」，
    发「网页版自带 API 测试二」→ 经 background 代理收到 mock 流式回复（思考 + 回答）；此前失败的那次「网页版自带 API 测试」已按 localStorage 精确过滤从 xh_chat_history 删掉
    （DevTools console 过滤含「网页版自带 API 测试」的 user 项 / 含「自带 API 测试回复」的 ai 项），清空配置后恢复「模型在线 · Deepseek V4.1 Flash」。
    测完已「清空自带 API」→ 未配置状态；关掉测试 tab（扩展 / 网页），回到 6 tab 停在「英雄联盟世界观地图-搜索」。

### v2.0.0dev34 变更（相对 dev33）—— 预留「自带 API（OpenAI 兼容）」接口（BYOK）

- 用户 2026-12-20 17:56：「预留接口，让他们可以接api。现在开销有点大，直接接我的api有点吃不消。」
- 设置 → 新增「自带 API（可选）」：勾选 `使用我自己的 API（OpenAI 兼容）` + `接口地址 Base URL` + `API Key` + `模型名`，
  `保存自带 API` / `清空自带 API`。存 `chrome.storage.local` 的 `xh_own_api`（{enabled,base,key,model}），默认关闭，不影响原来的行为。
  默认不勾 → 完全走原 XiaohaiGPT 后端；勾上后问答与待办识别直接发到用户自己的 OpenAI 兼容接口（如 DeepSeek / OpenAI）。
- 开启后：`sendQuery` → `requestOwnApiChat`：POST `${base}/chat/completions`（Authorization: Bearer key，stream:true）——
  system = 角色设定 + 当前页面上下文（text 14k / selection / elements 摘要）；再带最近 12 条对话；
  解析 OpenAI SSE（`choices[0].delta.content` / `delta.reasoning_content`）→ 包成现有 result 结构；带 4000/8000 max_tokens。
  `extract()` 的通用 LLM 路径 & `refreshJiaowuSource` 的 `/api/extract/deadlines` → `ownApiExtractDeadlines()`：
  非流式 chat/completions + 同款 EXTRACT_SYSTEM 提示词（含今天/星期）→ 解析 JSON `items`。
  畅课 `/api/todos` / Aula 小组件这些本地 / 站内接口的抓取不受影响。
- BYOK 模式下停用 / 跳过：`/api/health` 探活（connDot 显示「自带 API 已启用」）、聊天截图（不发）、`/api/doc/generate`（toast 提示）、
  `/api/doc/pdf` 全文、`/api/conversations` 同步（4s 轮询直接 return false）、`/api/doc/scanlog` 调试。
- 新增：`KEYS.ownApi`、`state.ownApi`、`normalizeOwnApi`、`isOwnApiOn`、`ownApiEndpoint`、`ownApiHeaders`、`ownApiChatSystem`、
  `buildOwnApiMessages`、`ownApiHttpError`、`requestOwnApiChat`、`ownApiExtractSystem`、`ownApiExtractDeadlines`、
  `handleSaveOwnApi`、`handleClearOwnApi`；popup.html 的 ownApi* 控件 & `.own-api-toggle` CSS。
### v2.0.0dev33 变更（相对 dev32）—— 表格列宽微调

- dev32 首测（UIA 已是 Table / GridItem，截图也出来了）但 `overflow-wrap:anywhere` + `word-break:break-word` 让第一列被压到按字换行：
  「Windows」被断成「Window / s」、「Linux 及 BSD」也两行。
- 改成 `overflow-wrap: break-word; word-break: normal`（不再影响 min-content 宽度）+ `th{white-space:nowrap}`；
  td code 同样 break-word。这样「Windows」整词不拆，长路径实在放不下就整词换行，再不行外层 `.md-table-wrap` 横向滚动。
### v2.0.0dev32 变更（相对 dev31）—— 侧栏回答支持 Markdown 表格

- 用户 2026-12-20 15:50 截图：答案里的 GFM 管道表格（`| 平台 | 目录 |` / `|---|---|`）被当普通段落显示成一堆竖线。
- `appendMarkdown` 新增 `splitMdTableRow` / `parseMdTableAt` / `appendMdTable`：
  表头行 + 分隔行（`:---` / `:---:` / `---:` 对齐）→ `<div class="md-table-wrap"><table class="md-table"><thead>…<tbody>…`；
  单元格走 `appendInline`（code / 粗体 / 链接 / 公式照常）；支持无首尾竖线、转义 `\|`、行内 code 内的 `|` 不切列。
  插在 blockquote 之后、列表之前；段落 while 条件加 `!parseMdTableAt(lines, i)`，所以「列表项后紧跟表格」「文字后紧跟表格」都会在表格前断开。
- `popup.css`: `.md-table-wrap`（横向滚动 + 圆角边框）、`.md-table`（border-collapse、11px、th 背景 card-soft、overflow-wrap:anywhere、td code 可断行）。
- 单测 `%TEMP%\xh_test_md_table.cjs`（用截图那张表）：表头 [平台,目录]、3 行、next=6；对齐/转义/code 内竖线 OK；非表格不误判。
### v2.0.0dev31 变更（相对 dev30）—— 侧边栏 ↔ 网页端对话上下文自动同步

- 用户 2026-12-19 19:18：「浏览器侧边栏疑似没有及时同步上下文」。
- 现象：侧栏 `state.messages` 只来自 `chrome.storage.local`，只有在「对话列表点开 / 网页端带 #xh_conv 切过来」时才从
  `/api/conversations/<id>` 拉一次。网页端续聊、或修了某轮回答之后，侧栏仍显示旧消息（甚至旧的坏回答），且看下文。
- 修（`popup.js`）：
  - 新增 `syncCurrentConversationFromServer()`：每 **4 秒**（仅侧栏可见 + chat tab + 未在生成）拉一次
    `GET /api/conversations/<sessionId>`，用 `messagesFingerprint()`（角色 + 内容前 80/后 80 + 长度 + 图片数；
    **不比 time**，本地/服务端毫秒戳本来就会差）和 `state.messages` 比对，不同就替换 → `saveChat()` + `renderChat()` + toast「已同步网页端的最新对话」。
  - 触发：`visibilitychange` 可见时、`window.focus`、切回 chat tab、`init()` 后 1.2s 立即一次；
    本地有 `.error` 占位（发送失败提示）时不覆盖；`sending` 中跳过；新会话 404 忽略。
  - `sidebarMessagesFromConv()` 抽出共用映射，**保留 user message 的 `images`**；`buildUserMessage()` 在气泡里渲染图片缩略图（点击新窗口打开，`apiUrl` 拼 `/api/chat-images/...`）；
    `messageForStorage` / `normalizeStoredMessages` 保留 `images`。
  - `popup.css` 加 `.user-images` 缩略图样式。
- 验证：网页端继续这个侧边栏对话后，≤4s 侧栏消息自动更新；侧栏内无需点列表。手动场景：切回侧栏/聚焦也会立即同步。

### v2.0.0dev30 变更（相对 dev29）—— 教务只抓「未完成考试」+ 头部按钮顺序

- 用户 2026-12-19 19:2x：「你抓得抓未完成的啊，预留一下吧。我现在考试功能还没出。」→
  `jiaowuExpandExamGroupsInPage` 正则只匹配 `^未完成考试(n)$`（不再点「已完成考试(1)」的过期旧考试）；展开返回空数组
  → `{ok:true,total:0,items:[],note:'考试还没出'}`（状态行「本科教务 ✓ 0 条（考试还没出）」）；以后未完成考试出了（n>0）
  就会照原路展开明细 → /api/extract/deadlines。旧的那条「计算机视觉 …（已完成考试）」是测试加的，已从待办删掉。
- 页面头部右上角顺序改为 **指示灯(connDot) → 对话(btnConvs) → 设置(btnSettings) → ✕(btnClosePanel)**；
  新增 `#btnClosePanel`（i-close）+ `closeSidePanel()`：优先 `chrome.sidePanel.close()`（Chrome 141+），否则 `window.close()`。
- ⚠️ Edge 原生侧栏顶部那行「XiaohaiGPT 网页助手 + ✕」是浏览器自己的侧栏标题栏（不是扩展页面 HTML，UIA 里是单独的
  Text/Button，不在 panel Document 里）；Chromium 有 feature request 但**没有 API 能隐藏/移动它**（见
  https://issues.chromium.org/issues/406190886）。扩展这边只能改我们自己页面的 header（现在带自己的 ✕）。
### v2.0.0dev29 变更（相对 dev28）—— 来源标题去重 + 教务条目链接

- dev28 实测三源全通：状态「畅课 ✓ 12 条 · 本科教务 ✓ 1 条（新增 1） · Aula ✓ 1 条」→ 待办 13→14 条。
  新增：考试「计算机视觉 期中、八周结课考试」2026-11-05 15:00 · C405 · 闭卷笔试；主讲教师：严彦阳；已完成考试。
  ⚠️ 教务页面现在只展开了「已完成考试(1)」这一条（页面「未完成考试(0)」；期末块的 已排考试 2 没有可展开条目）。
- 修：`SOURCE_PAGE` 的 title 改成「我的考试安排 / 首页 - 中国传媒大学」（否则来源显示成「本科教务 · 本科教务 · 我的考试安排」）；
  教务结果带 `page:{url: last.href, title:'我的考试安排'}`（来源链接直接落在考试安排页）；sanitizeStoredTodos 迁移旧 source_title。
### v2.0.0dev28 变更（相对 dev27）—— 教务入口候选（常用服务里的 data-url 是错的）

- dev27 实测：登录后门户「常用服务」里也出现了「我的考试安排」（div.p_head_service_item），它的 data-url
  id=119dde41… 实测跳到 **创新创业训练计划管理**（`cxcyxljhgl/*default/index.do#/zy`）——是门户的坑。
  菜单卡片 p_card 的 data-url id=b5f84a8e… 才对（`studentWdksapApp/*default/index.do?EMAP_LANG=zh#/wdksap`）。
- 修：`probe.nodes` 里把所有候选 data-url 拿出来，**p_card 的排前面**，逐个 `tabs.update` 导航并用落地页文字
  （我的考试安排 + 考试承诺书/已排考试）校验，不对就换下一个。
### v2.0.0dev27 变更（相对 dev26）—— 教务：受理承诺书 + 展开考试明细

- dev26 实测：data-url 导航成功 → `studentWdksapApp/*default/index.do?EMAP_LANG=zh#/wdksap`（我的考试安排）。
  页面先弹「考试承诺书」+「确认」按钮（不是「我已阅读」）；确认后是考试安排总览（484 字），
  真正的考试明细要点「已完成考试(1) / 未完成考试(0)」才展开（点开后有 计算机视觉 · 考试时间：2026-11-05 15:00-17:00 · 考试地点：C405 …）。
- 修：`jiaowuClickVisibleTextInPage('确认')`（只点可见节点）关承诺书 → `jiaowuExpandExamGroupsInPage()` 点开有数字的
  「已完成考试(n) / 未完成考试(n)」→ 文本含「考试时间：」才算读到 → 送 /api/extract/deadlines。
### v2.0.0dev26 变更（相对 dev25）—— 教务不走点击，直接导航到卡片 data-url

- dev25 实测：教务门户「我的考试安排」是 `div.p_card` 卡片（`div.p_card_name`），里面 `[data-url]` 的值是
  `/dtjwapp/sys/emaphome/appShow.do?id=b5f84a8ed330481ca1efd1753d95a504`。之前的 JS `.click()` 返回 true 但没有任何反应
  （15s 内无新标签页、门户标签页也没跳转 —— window.open / Angular 点击被弹窗拦截）。
- 修：`jiaowuProbeInPage` 顺手把卡片的 data-url 带回来；`refreshJiaowuSource` 用 `chrome.tabs.update(tabId,{url: 绝对 URL})`
  直接导航（不再点卡片）。点击路径保留作 data-url 缺失时的兜底。
### v2.0.0dev25 变更（相对 dev24）—— 自动汇总第一轮实测修复

- dev24 首跑：畅课 ✓ 12 条（扩展上下文直连 /api/todos 带 cookie 成功）；Aula ✓ 0 条（小组件刚挂载时只有标题，items 空就提前 break 了，
  条目是异步来的）→ 改成 `found && items.length>0` 才停，超时但见过 found 则按 0 条成功。
- 教务 ⚠：点完「我的考试安排」后，找新标签页时把 Aula 源同时开的后台标签页误认成考务页 → 加了 bkjw.cuc.edu.cn / 考试 标题过滤，
  先检查门户标签页是否自己跳转，再找新的教务标签页。
- `xhDebugLog` 累积每次日志再整体 POST scanlog（原来只留最后一次，probe 的节点 HTML 被覆盖）。
### v2.0.0dev24 变更（相对 dev23）—— 打开侧栏自动汇总三个网站的待办

- 侧栏一打开（`init()` → `refreshAllSources('open')`）就并行拉三站，不用先打开畅课 / 教务 / Aula 页面；DDL tab 多了「⟳ 刷新三个网站」按钮 + 一行 `#sourceStatus` 状态。
- 畅课：扩展上下文直接 `fetch('https://courses.cuc.edu.cn/api/todos?no-intercept=true', {credentials:'include'})`（host permission + 浏览器 cookie），映射同 `mapChangkeApiTodo`。
- Aula：`chrome.tabs.create({active:false})` 后台标签页 → `#/home` → 轮询 `readAulaUpcomingInPage`（45s） → 读完关掉标签页。
- 本科教务：后台标签页 → `emaphome/portal/index.do` → JS 点「我的考试安排」→ 可能新开标签页 → 点「我已阅读」→ 读考试表格 → 后端 `/api/extract/deadlines`（kind=exam）。
- 合并：`mergeAutoSourceResult` 走 `normalizeExtractedItem` + todoKey / api_id 去重；来源标 畅课 / 本科教务 / Aula；已存在 / 已完成的不动。
- 诊断：`xhDebugLog` → `POST {api}/api/doc/scanlog`（写 data/uploads/scanlog.json）。

### v2.0.0dev23 变更（相对 dev22）—— 修 allFrames 参数位置（Aula Turnitin iframe）

dev22 实测「重新读取」在 Turnitin 弹窗打开时只多 58 字（622→680），没拿到 iframe 里的 Instructions / Due Date。
根因：`chrome.scripting.executeScript` 的 `allFrames` 属于 `target`（`target:{tabId, allFrames:true}`）；dev22 写在了顶层
（`{target:{tabId}, allFrames:true}`）→ 被忽略，只注入主 frame，`frameId === 0` 被过滤 → collectSubframeTexts 恒 []。
修：`collectSubframeTexts` 改成 `target: { tabId, allFrames: true }`。其余同 dev22。

### v2.0.0dev22 变更（相对 dev21）—— Aula（考文垂大学课程平台）适配

用户 15:22 在 Edge 打开 `https://coventry.aula.education/#/dashboard/<id>/journey/assignments`，切到「DDL / 考试」tab，
提示「这个页面看起来不是待办页，已按通用识别。」→ 要求「针对 aula 进行一下适配」。

- **认源**：`srcOf` 增加 `*.aula.education` → `aula`；`SRC_LABELS` 加 `aula: 'Aula'`；`sanitizeStoredTodos` 白名单加 `aula`。
  设置页/空态建议、提取提示文案都补了 Aula：`suggestionQueries` 对 aula → ['总结当前页面重点','这页有哪些作业或 DDL？','这页的截止日期是什么？']；
  `extractBlockState` 的 isTarget 加 aula（不再显示「不是待办页」）。
- **Aula 专属抽取** `readAulaUpcomingInPage()`（页面内执行）：读 Aula 首页（#/home）的「Upcoming assignments」小组件：
  `标题 → 课程 → Due Date: dd/mm/yyyy → Due soon`（按 innerText 解析，不吃 React 类名）；dd/mm/yyyy → yyyy-mm-dd。
  `extract()` 里 src==='aula' 时先走这个 → 有小组件就用它（**不再走通用 LLM**，避免把 Aula 首页公告流里的旧考试/旧比赛也抓成待办）；
  没小组件（课程 Assignments/Materials 页）→ 回退通用页面文字识别并提示到首页抓。
  实测 Home 页 1 条：`CUH402CMD-Resit-Coursework · CUH402CMD - Database Systems - 2526SEPDEC · 2026-12-26`
  （`Due Date: 26/12/2026`）。
- **跨源 iframe 文字**（Aula 作业详情在 Turnitin iframe 里）：新增 `readFrameTextInPage` + `collectSubframeTexts`（`executeScript{allFrames:true}`），
  `readActiveTab` / `readExtendedPageContextForExtract` 把非顶层 frame 的 innerText 以
  「【页面内嵌框架文字（iframe）】」拼进 page text（≤20000/24000 上限；`rawTextLength` 仍只算主 frame，避免 measure 抖动）。
  这样打开作业的 Turnitin 弹窗（Instructions / Start Date / Due Date / Feedback Release Date / Max Points）后点「重新读取」，文字也进上下文。
- 版本：extension dev21→**dev22**（manifest 2.0.0.22 / zip `xiaohaigpt-extension-v2.0.0dev35.zip`）。
  `xiaohaigpt.html` 未改动（仍 dev22）；本次没动页面文件。

### v2.0.0dev21 变更（相对 dev20）—— 园区内默认骑行 + 百度路线用规范 POI 名

用户 2026-12-18 13:27 反馈（截图）：「也没显示路径在哪」「园区内你自动骑行优先，我们这都骑电动车出来的」。
- **默认模式由后端 `navigation.default_mode` 决定**：起终点都在园区 `shuttle_zone` → 默认「骑行」；其他 → 默认「驾车」。
  `buildNavCard` 读 `nav.default_mode` 选中对应 tab（原来写死 drive）。
- 骑行 tab：百度网页版不支持 `mode=riding`（302 回地图首页）→ 后端 `links/embeds` 的 ride 复用驾车路线页
  （电动车走车行道），`modes[ride].note` 说明「要精确骑行导航请用百度地图 App 选骑行」。
- 去掉之前「步行可能只显示地图首页」的前端 note（百度这条是 name 解析问题，不是 walking 不支持）。
- 后端 dev22 同时给 `campus_nav.json` 补 `baidu_name`（百度 suggestion 核到的规范 POI 名）→ 链接用规范名，
  百度能正常出路线（实测 生活一区→公共教学楼 显示 2分钟/570米 路线）。

### v2.0.0dev20 变更（相对 dev19）—— 对话列表打通 / 默认线上 API / favicon / 导航卡

用户 2026-12-18 中午的九点大改（网页端 xiaohaigpt.html 同步改）：
- **默认 API 地址**：`DEFAULT_API_BASE` 从 127.0.0.1:8799 改为 **https://hic.zihuanana.top/copilot**（普通用户装完即用）；
  本机预览可在设置里改回 127.0.0.1:8799。设置页文案 / 页脚 / 重置 toast 同步改。
- **page_context.favicon**：`readPageContextInPage` 取 `link[rel~=icon]`（无则 origin+/favicon.ico），
  `buildChatPageContext` 带上 favicon → 后端存进对话记录的 page（对话列表显示）。
- **对话列表（与网页端共用 /api/conversations）**：头部新增「对话列表」按钮（💬）→ 浮层：
  每项 favicon + 标题 + 轮次/时间 + 删除；点 favicon → 打开原网页并切侧栏到该对话（tabsCreate + loadConversationIntoSidebar）；
  点标题 → 新标签打开网页版 `/xiaohaigpt?session=<id>`；刷新 / 删除（/api/conversations/delete）。
- **网页端 favicon 点击联动**：网页端对话列表点 favicon 会打开 `page.url#xh_conv=<id>`；
  `background.js` 的 `tabs.onUpdated` 捕获 `xh_conv=` → `chrome.storage.local.xh_pending_conv`；
  `popup.js` init + storage.onChanged 监听 → `loadConversationIntoSidebar(id)`，实现「网页 + 插件」状态。
- **长程对话**：后端 SessionStore max_turns 8→40、conversation_history -16→-40；内存丢失时用 conversations 记录恢复。
- **导航卡**：`normalizeStoredMeta` / `makeAssistantMessage` 新增 `navigation` 字段透传；`buildAssistantMessage` 渲染
  百度地图导航卡（模式切换 / iframe / 「在百度地图打开」/ 打车 / 摆渡车占位）。
- 其他：网页端移除默认四问 / 清空会话 / 顶部线路图与返回文件库按钮、新增左侧「对话管理栏」、语音输入内嵌输入框、新 logo 等（详见 AGENTS.md dev20）。
- 版本 dev20：manifest 2.0.0.20 / dev20 / zip `xiaohaigpt-extension-v2.0.0dev35.zip`。

### v2.0.0dev19 变更（相对 dev18）—— 文档任务升级：用户选格式（docx / md）+ LLM 重新排版 + Word 原生公式

用户反馈（10:04）：「单纯把答案摘进文档其实并不太好看。而且 tex 格式也不显示。整理文档这种，第一，让用户自己选择格式（docx/md），
然后生成文档的时候要自己再排版一遍。我们要充分发挥 api 的能力。」

- **格式选择**：回答下的按钮改为 `📄 存为 Word (.docx)` + `📝 存为 Markdown (.md)`（原来只有一个 Word 按钮）；
  `exportAnswerAsDoc(msg, btn, fmt)` → POST `/api/doc/generate` 带 `format: 'docx'|'md'`。
  md 走 `/api/doc/<id>.md`；`doc_file_path(id, fmt)` / server GET 支持 .md。
- **LLM 重新排版**（`document_export._compose_document_markdown`）：用 Chat Completions API
  （`ProviderConfig.from_env()`，deepseek-flash，thinking enabled，max_tokens 32768，timeout 300s）
  把原始回答重排为正式 Markdown：`# 标题` + 导读 + 目录 + `##/###` 章节 + 段落/列表/表格/引用 + `## 小结` + `## 说明`，
  数学用 LaTeX。失败自动回退原文（不阻断生成；steps 显示「重新排版（回退）」）。
- **docx 排版升级**：`_parse_blocks` 新增 `math`（$$…$$ 独立公式）、`table`（Markdown 表格 → Word 表格 + 表头底色）、`code`；
  行内 `$...$` 也进 OMML。
- **LaTeX → Word 原生公式**：`doc_katex_mathml.cjs`（KaTeX `output:'mathml'`，用 `SITE_ROOT/vendor/katex/katex.min.js`）
  → Office `MML2OMML.XSL`（`C:\Program Files\Microsoft Office\root\Office16\MML2OMML.XSL`，可用 `CAMPUS_MML2OMML_XSL` 覆盖）
  → `<m:oMath>` 直接 append 到段落（`copy.deepcopy`）。转换失败就退回 `$…$` 原文（不会崩）。
  实测 ch11 总结：LLM 重排 15s → `机器学习第11章 聚类内容整理.docx`（43,657 B / 76 段 / 3 张表 / 4 个公式块 → document.xml 48 个 m:oMath / 0 个裸 `$`）。
  md 版本：`机器学习第11章 聚类（Clustering）内容整理.md`（9,426 B）。
- 版本 dev19：manifest 2.0.0.19 / dev19 / zip `...dev19.zip`；页面 about-ver dev19 + aioffi 同步。

### v2.0.0dev18 变更（相对 dev17）—— 去掉「强制十条引用」

用户指着 118 页总结下面的「📚 参考来源 · 10 条（新生常见问题、学生手册…）」说：
「这是之前要求强制十条引用导致的，现在可以去了」。根因两条：
1. 扩展 + 网页请求里写死 `top_k: 10`（契约默认 6）；→ 改回不传（走后端默认 6）。
2. 前端「参考来源」把 `citation_metadata`（= 全部 evidence，不解自引用）全列出来；→ 改为**只列回答正文里真正引用过的 [Sx]**：
   - 扩展 `buildRefs`: `const citedSet = new Set(meta.citations)`；无 citations 直接 return null；`if (!citedSet.has(id)) continue`。
   - 网页 `citationsHTML(meta, citations)` 同样按 `data.citations` 过滤（调用处改 `citationsHTML(data.citation_metadata, data.citations)`）。
   - 联网来源（search_results / W 编号）路径未动。
效果：像 118 页总结这种不引用 [Sx] 的回答不再挂 10 条无关来源；只有真写了 [S1] 的回答才显示对应引用。
版本：manifest 2.0.0.18 / dev18 / zip `xiaohaigpt-extension-v2.0.0dev35.zip`；页面 about-ver dev18 + aioffi 同步。

### v2.0.0dev17 变更（相对 dev16）—— 告诉模型「存为 Word 文档」按钮存在

dev16 已实测：重问「帮我把这118页的所有内容整理成文档」→ 扩展自动读 PDF 全文（toast 118 页/15,038 字）→
模型答了完整的六节摘要（开头「好，我已通读 ch11-Clustering.pdf 全部 118 页」）。
但结尾还是说「我这边只能给出整理后的文本，没法直接导出成 Word/PDF 文件」——它不知道回答下面就有「📄 存为 Word 文档」按钮。
修：`composition.FORMAT_RULES` 加【文档导出】段 —— 用户要文档时把完整内容写进 answer，
并告诉他「点回答下方的『📄 存为 Word 文档』即可导出 .docx」，**不要再说无法导出 / 让用户复制保存**。

### v2.0.0dev16 变更（相对 dev15）—— 提问时自动带上 PDF 全文（agent 基础操作）

用户反馈（09:37 截图）：再问「帮我把这118页的所有内容整理成文档」，模型仍答「我暂时做不到——只有当前这一页画面」。
原因：dev15 的 PDF 抓取只有「📥 抓取本页 PDF」手动按钮，抓到的文本没进聊天上下文。dev16 打通：

- **扩展 `ensurePagePdfText()`**（`sendQuery` 里、`buildChatPageContext()` 之前调用）：
  扫当前页（`scanFilesInPage` → `viewer-file`）→ `extensionFetchUrlToBase64` → POST `/api/doc/pdf` → 拿 `data.text`
  → `state.page.pdf = {url,name,pages,chars,text}`；按 file URL 缓存在 `state.pdfCache`（同页再问不重下 9.8MB）。
  无 PDF 查看器的页面直接返回 null，不打扰。加载中 toast「📄 检测到内嵌 PDF，正在自动读取全文…」、
  成功「✅ 已自动读取 PDF 全文：118 页 / 15,038 字」。
- **`buildChatPageContext()`** 在 `page_context` 里带 `pdf: {name, pages, chars, text}`（≤40k 字）。
- **后端**：`/api/doc/pdf` 返回增加 `text`（≤60000 字）；`page_context.normalize_page_context` 增加 `pdf` 字段
  （`PAGE_PDF_TEXT_MAX=40000`；登录页仍一律清空）；`page_context_digest` 加 `pdf_len=`。
- **提示词**：`composition.PDF_CONTEXT_RULES`（新增）—— 有 `page_context.pdf` 时明确告诉模型「这是整份 PDF 全文，
  截图只是当前一页；不要因为截图只有一页就说读不到全文；按 pdf.text 回答整份/118页/总结/整理/翻译类问题」；
  `SCREENSHOT_SYSTEM_NOTE` 也补了同一句。`PAGE_CONTEXT_RULES` 的触发条件加上 pdf。
- 侧栏 UI：page pill 与 composer 提示追加「· PDF 全文 15,038 字 / 118 页」「· 已带 PDF 全文 …」。
- 版本：manifest 2.0.0.16 / dev16 / zip `...dev16.zip`；页面 about-ver dev16 + aioffi 同步。

### v2.0.0dev15 变更（相对 dev14）—— 真正抓到 ch11-Clustering.pdf

dev14 的「📥 抓取本页 PDF」跑通链路但选错了目标（拿到 49 页的 PPTX，是另一份课件）。dev15 修正 + 完善：
1. **从 PDF 查看器 iframe 取真实文件 URL**：`/note-bene/pdf-viewer?file=<encoded>&name=ch11-Clustering.pdf&upload_id=...` →
   `file` 参数就是 `https://media.courses.cuc.edu.cn/download/file/<hash>?timestamp=...&token=...&name=ch11-Clustering.pdf`；
   scan 里新增 `viewer-file` 候选（优先于页面「下载」链接 / resource）。
2. **页面内 fetch 被 CORS 挡**（media 跨源）→ 回退**扩展页面上下文 fetch**（`<all_urls>` host permission）→ arrayBuffer → base64 → POST。
3. 后端 `ingest_pdf` 支持三种容器：裸 PDF（pypdf）/ ZIP 里的 PDF / **PPTX**（python-pptx 抽每页文字 + 备注）；
   `/api/doc/pdf` body 上限 150MB（proxy 200MB；实测 blob 是 46.5MB PPTX 时 32MB 的 proxy 413）。
4. 成功：`a653f1268423.pdf` **9,851,605 字节 / 118 页 / 15,038 字**（`ch11-Clustering.pdf`，首行 "Chapter 11 Clustering"）；
   toast「✅ PDF 已抓取：118 页 / 15,038 字（有字页 …）」。
5. 调试：`POST /api/doc/scanlog` 把 scan 结果写 `data/uploads/scanlog.json`（dev 期临时诊断，可留可删）。
6. 由抽出的全文经 `/api/chat` 总结 → `/api/doc/generate` 生成
   `D:\Download\机器学习[01] 第11章 聚类（ch11-Clustering）课件总结.docx`（18 段 / 41KB）。
   ⚠️ 模型答案里有 `$...$` LaTeX（Word 不渲染，原样保留）；`\boldsymbol` 曾被 JSON 解成 `\b`+`oldsymbol`（控制符 0x08）→ doc 生成前需去掉控制字符。

### v2.0.0dev14 变更（相对 dev13）

**主动 fetch 本页 PDF（挑战「禁用下载」）。** 每条 AI 回答下新增「📥 抓取本页 PDF」按钮：
1. `scanFilesInPage`（页面上下文）：扫 `a[href]`（含 `.pdf` / `/api/uploads/`）、iframe、embed/object、`performance` 资源，找候选链接 + 读取 viewer iframe 标题；
2. 选当前查看的那份（viewer 标题匹配 label；否则 `/api/uploads/` 优先）→ 页面上下文 `fetch(url, {credentials:'include'})` 拿 arrayBuffer（带登录 cookie）→ base64；
3. `POST /api/doc/pdf`（JSON `{url, filename, data}`，上限 60MB）→ 后端 pypdf 抽每页文本 → 存 `data/uploads/<id>.pdf/.txt` → 回 `{pages, chars, pages_with_text, preview}`；
4. toast 显示「✅ PDF 已抓取：N 页 / X 字」。

后端：`document_export.ingest_pdf()` + `server._handle_doc_pdf()`（校验 `%PDF` 魔数）。
（对 ch11-Clustering.pdf：`https://courses.cuc.edu.cn/api/uploads/21264033/blob`；ch010：`.../reference/15727812/blob`）
版本 `2.0.0dev14`。

### v2.0.0dev13 变更（相对 dev12）

**修正 dev12 的底色没生效**：dev12 的 bump 脚本只改了版本号，忘了把 `popup.css` 的 `--bg` / `--bg-grad` 写回文件（仍是 dev11 的 `#f0fbfb`）。dev13 真正写入纯白 `#ffffff`（浅色主题），并重建 zip / 重新生成页面。
- `popup.css`: `--bg: #ffffff; --bg-grad: #ffffff;`（浅色 `:root`）
- 页面 about-ver / manifest / zip 全部 dev13。

### v2.0.0dev12 变更（相对 dev11）

**底色换回白色。** 用户要求：dev11 为对齐 Edge 侧栏圆角容器而设的浅青白 `#f0fbfb` 改回纯白 `#ffffff`（浅色主题 `--bg` / `--bg-grad`）。四角灰线是 Edge 自己画的侧栏边框（页面 CSS 改不了）；不再做颜色匹配。其余不变。

### v2.0.0dev11 变更（相对 dev10）

**四角「白边」修复：底色对齐 Edge 侧栏 chrome。** Edge 的侧栏是 rounded container：圆角外露出的底色实测 `#F0FBFB`（浅青白，随浏览器主题）；页面原来偏蓝的 `--bg: #f3f5fa` / 渐变 `#f5f7fb` 和那圈白接不上，四角看起来像空了一块。现在把浅色主题的 `--bg` / `--bg-grad` 改成 `#f0fbfb`（与浏览器侧栏标题栏/圆角底色一致），四角自然融进浏览器样式。仅改 token，无结构变化。

### v2.0.0dev10 变更（相对 dev9）

1. **文档任务（作业要求 → 总结文档 → 下载 Word）**：每条 AI 回答下方新增「📄 存为 Word 文档」按钮。点击后调用后端 `POST /api/doc/generate`（带原问题=作业要求、回答正文、页面标题/网址、联网来源）→ 后端「文档任务」：解析输入 → 生成提纲 → python-docx 写 A4 Word（标题/说明/多级标题/列表/引用/页脚页码/参考资料）→ 重新打开回读校验 → 存 `data/docs/<id>.docx` → 返回 `download_url` → 扩展用 `chrome.downloads.download` 直接下载。生成结果保留 24 小时。
2. 文档任务不是问答链路：单列 `document_export.py` + `/api/doc/*` 路由；后续可扩展 PDF/PPT、模板、LLM 重排。
3. 版本 `2.0.0dev10`（manifest `2.0.0.10`）。

### v2.0.0dev9 变更（相对 dev8）

1. **LaTeX 公式渲染**：模型 prompt 要求数学公式用 `$...$` / `$$...$$`；网页与插件都内置 KaTeX（本地 `vendor/katex`，不依赖外网 CDN）；网页 `renderAnswerWithRefs` 与插件 `appendInline` 支持行内/独立公式，块级公式可横向滚动、不撑破气泡/手机屏。
2. **长上下文**：聊天页面上下文上限 text 6000→**20000** 字、html 12000→**24000**、elements 200→**300**、selection 2000→4000；多轮记忆 4→**8 轮**（SessionStore max_turns 8 / conversation_history 取 -16）。
3. **基本控制操作（actions）**：带 page_context 时模型可在 JSON 里给 `actions`（`open` / `download` / `click`，最多 3 个）；插件在回答下方渲染按钮，**用户点了才执行**：open→新标签页打开；download→`chrome.downloads.download`（新增 `downloads` 权限）；click→在当前页面按按钮文字找元素 `click()`。url 只认页面 elements 里真实出现过的 http(s) 链接；绝不代填账号密码/提交表单。
4. 版本 `2.0.0dev9`（manifest `2.0.0.9`）。

### v2.0.0dev8 变更（相对 dev7）

1. **截图回来了：fetch + 截图都要有**。畅课 PDF / 课件是 canvas 渲染，`text/html/elements` 里看不到 PPT 内容 —— 用户问「这页讲什么 / 这页啥意思」靠纯文本答不准。现在每次发送问题前用 `chrome.tabs.captureVisibleTab` 抓当前可见画面截图（JPEG，缩到宽 ≤1600，q0.78），随 `page_context.screenshot`（data URL）一起发；后端把它作为 `image_url` 附在 user 消息末尾（不塞进 JSON 文本），并加了【随消息附上的当前网页截图】说明：问「这页」时以截图实际内容为主要依据，可结合通用知识讲解。登录页不截图；截图失败不影响提问（仍带 text/html/elements）。截图只在本次请求使用，不存 storage。（实测 `captureVisibleTab` 只认 `activeTab` 或 `<all_urls>`，侧边栏打开时 activeTab 不生效 → manifest 增加 `<all_urls>`；重载后扩展管理会显示「读取和更改所有网站上的数据」。）
2. 后端同版本配合：`/api/chat` 与 `/api/chat/stream` 的 JSON 上限由 64KB 提到 4MB（仅这两个接口）；`page_context` 接受 `screenshot`（`data:image/(jpeg|png|webp);base64`，≤3MB，登录页强制丢弃）。
3. 版本 `2.0.0dev8`。

### v2.0.0dev7 变更（相对 dev6）

1. **SPA 异步正文的二次重读**：dev6 路由一变就重读，但畅课正文是异步渲染的 —— 路由已变、刚读到的还是骨架（实测 146 字），过一会儿才 425 字。现在每个 1.5s tick 还会用轻量 `measurePageInPage` 量正文长度（不建快照），与已读长度差 >15% 或 >120 字就自动重读（2.5s 冷却）。
2. 后端同版本配合：**页面讲解用通用知识 / 联网**（PAGE_CONTEXT_RULES 第 7 条：问「这页说的什么意思」按普通知识讲解，可用世界知识，可触发 `web_search_needed`；DeepSeek 联网工具现在带上 page_context 的标题/网址/文字，并放宽「只答校园」限制）；校验失败自动重试一次（不再直接落抽取式把好答案换成不相干 FAQ）；dialog log 记录 `composer_warning`。
3. 版本 `2.0.0dev7`。

### v2.0.0dev6 变更（相对 dev5）

1. **修「页面已经变了，侧栏还在拿旧页面回答」**：畅课是 SPA（`#/` 路由），从首页点进课程/作业页时 URL 只变 hash、不整页刷新，侧栏仍停在旧页面的 `user/index#/`（1,202 字）→ 问「总结当前页面重点」答成了旧页面里的内容并引到无关资料（用户截图）。现在：
   - 侧栏每 1.5s 核对当前标签页 URL/标题，**hash 变了就自动重新读取页面上下文**；另监听 `chrome.tabs.onActivated` / `onUpdated` 即时触发。
   - **发送前再核对一次**（`sendQuery` → `syncActivePageIfChanged()`）：即使刚切页面不到 1.5s，也会先重新读取再带 `page_context` 提问。
2. 新增 `syncActivePageIfChanged()`（`reloadPage()` 复用），只在活动标签页 URL 或标题与 `state.page` 不一致时触发，避免无谓重读。
3. 版本 `2.0.0dev6`（manifest `2.0.0.6`）。

### v2.0.0dev5 变更（相对 dev4）

1. **修「12 个待办只抓到 8 个」**：dev4 的 API 映射仍按 `kind|course|title|due` 去重 —— 同一门课里存在多条**同名、同截止时间**的待办（如「课后作业」×3、「实验报告」×3）时会被误合并。现在每条畅课待办带上 `api_id = changke:<kind>:<id>`，**按 API id 去重**，同名同期的多条都能保留。
2. 旧版（无 api_id）留下的条目会按「标题+截止时间+课程（包含/为空也算）」宽松匹配升级（补 `api_id`、回填课程/深链等），不会重复添加；没有 api_id 的 LLM 路径仍按原 todoKey 去重。
3. toast / hint 会显示「全部 12 条，新增 4 条，更新旧条目 8 条，现有 12 条」这样的明细，方便核对。
4. 版本 `2.0.0dev5`（manifest `2.0.0.5`）。

### v2.0.0dev4 变更（相对 dev3）

1. **畅课待办改用站内接口，一次拿全**：用户反馈首页「待办事项」列表没展开就抓不全。现在在畅课页面点抓取时，扩展在页面上下文里同源 `fetch('/api/todos?no-intercept=true')`（带登录 cookie）→ 取 `todo_list` 的**全部**条目（不依赖页面文字 / 6000 字截断 / 是否展开）；按 `type` 分 exam/ddl，`end_time` 转本地时间，生成 `learning-activity#/...` 深链（考试为 `#/exam/<id>`）。接口失败或未登录才回退原来的「页面文字 → /api/extract/deadlines」。
2. **抓取按钮按语义筛选**：自动识别 = 全部；抓取 DDL = 非 exam；抓取考试安排 = exam（对 LLM 回退路径同样生效）。
3. **回退路径放宽上限**：其它页面（教务等）先重新读取页面（24000 字 / 36000 html / 800 元素）再交给后端；后端 `page_context` 同步放宽至 24000/36000/800，提示词要求逐条列出所有事项、上限 120 条，`max_tokens` 8000。
4. 版本 `2.0.0dev4`（manifest `2.0.0.4`）。

### v2.0.0dev3 变更（相对 dev2）

1. **修「已经在畅课页面了却提示无法读取 / 无地址」**：`host_permissions` 原来只写了 `https://menu.courses.cuc.edu.cn/*`，而实际畅课地址是 **`https://courses.cuc.edu.cn/...`** → 没权限 → `tabs.query` 拿不到 url（显示「无地址」）、`chrome.scripting.executeScript` 报没有读取权限。现改为 `*://*.cuc.edu.cn/*` + `*://cuc.edu.cn/*`，覆盖畅课 / 教务全部子域。
2. `srcOf()` 认 `courses.cuc.edu.cn` 为畅课；空态「打开畅课 ↗」按钮改指 `https://courses.cuc.edu.cn/`；权限错误文案改成提示去扩展管理看「站点访问权限」。
3. 改完在 `edge://extensions` 里点「重新加载」让新的 host_permissions 生效（必要时确认扩展详情里的站点访问权限为「在 cuc.edu.cn 网站上」）。

### v2.0.0dev2 变更（相对 dev1）

1. **网站 logo 改用转曲版**：站内 `logo/logov2-01-web.svg` / `logov2-03-web.svg` 换为用户新提供的 `logov2new-01.svg` / `logov2new-03.svg`（文字已转曲，不再依赖字体）；白字深色版 `logov2-02.svg` / `logov2-04.svg` 同步重做。
2. 插件图标用的蓝色徽标路径与旧版一致（未变）；本次只同步版本号。

### v2.0.0dev1 变更（相对 2.0.0）

1. **弹窗 → Side Panel**：`manifest.side_panel.default_path = "popup.html"`，`permissions` 加 `sidePanel`，移除 `action.default_popup`；`background.js` 调 `chrome.sidePanel.setPanelBehavior({openPanelOnActionClick:true})`（启动 + onInstalled 都设）。CSS 去掉固定 420×600，改为 `width:100%` / `height:100vh` / `min-width:320px` 自适应；`popup.html` 仍可单独打开做测试。
2. **蓝色 logo**：`icons/icon{16,32,48,128}.png` 由站内蓝色徽标 `logo/logov2-03-web.svg` 渲染裁切生成（透明背景、方形取徽标）；`brand-mark` / `empty-mark` / favicon 同步换新。旧绿黄星标已移除。
3. **站点字体**：`fonts/GoogleSansFlex.woff2` → `"Google Sans"`（拉丁/数字，wght 100–900），`fonts/OppoSans-subset.woff2` → `"Oppo Sans"`（中文）；`popup.css` 加 `@font-face`（`font-display:swap`），`--font` 改为 `"Google Sans","Oppo Sans",…`。
4. **直接抓 HTML / DOM**：`readPageContextInPage()` 在页面里（仅操作 clone）生成 `html` 快照 + `elements` 清单，`text/selection` 照旧；登录页四类内容全部为空。`page_context` 随问答与抓取请求一起发送（后端已支持，详见接口约定）。
5. **版本号**：`manifest.version = "2.0.0.2"`（数字格式）、`version_name = "2.0.0dev2"`；面板与 README 显示 `2.0.0dev2`；zip 改名 `xiaohaigpt-extension-v2.0.0dev2.zip`。

---

## 1. 安装

### Edge

1. 解压 `xiaohaigpt-extension-v2.0.0dev35.zip`（或直接使用本 `extension/` 目录），得到一个包含 `manifest.json` 的文件夹。
2. 地址栏打开 `edge://extensions/`。
3. 打开左下角（或页面右上）的「**开发人员模式**」。
4. 点击「**加载解压缩的扩展**」，选择包含 `manifest.json` 的文件夹。
5. 在工具栏「扩展」里把「XiaohaiGPT 网页助手」固定出来，**点击图标**——它会在浏览器右侧打开**侧边栏**（不是弹窗）。
6. 若侧边栏没有出现：确认 Edge 是较新版本（Chromium Side Panel API，114+），在扩展管理页点「重新加载」后再点一次图标；或在扩展详情里确认「站点访问权限」已包含畅课 / 教务。

### Chrome

1. 地址栏打开 `chrome://extensions/` → 打开右上角「**开发者模式**」。
2. 点击「**加载已解压的扩展程序**」，选择本文件夹。
3. 如未显示在工具栏：点击扩展拼图图标 → 把「XiaohaiGPT 网页助手」固定。
4. **点击图标**打开右侧 Side Panel。

> 从 2.0.0 升级：覆盖目录后在扩展管理页点「重新加载」。`action.default_popup` 已移除，点击图标应打开侧边栏；若仍弹出旧弹窗，请移除扩展后重新「加载解压缩的扩展」。
>
> 单独调试：`popup.html` 仍可直接作为页面打开（宽 100% / 高 100vh / min-width 320），但此时当前标签页是扩展页本身，会显示「无法读取」，属预期。
>
> 线上 1.5.0 目前**还没有** v2 的 `page_context` / `extract/deadlines` 接口。等后端上线后再把 API 地址改成 `https://hic.zihuanana.top/copilot`；现在请用本机预览 `http://127.0.0.1:8799`。

---

## 2. 怎么用

### 2.1 问当前页面

1. 在浏览器里打开想了解的页面（畅课、教务或任意普通网页），点击扩展图标打开侧边栏。
2. 顶部「当前页面」卡显示标题、网址与读取状态：
   - `已读取 · N 字 · M 元素`：已读取可见文字（`document.body.innerText`，≤20000 字）、清洗后的 HTML 快照（≤24000 字符）与控件清单（≤300 条）；选中文字 ≤4000 字。鼠标悬停状态胶囊可看「可见文字 / HTML 快照 / 结构元素」的具体数量。
   - `页面无可见文字`：页面能读，但没有可见文字（仍会附带 HTML 结构，若存在）。
   - `无法读取`：`chrome://`、`edge://`、扩展页、受限页等，会给出说明；此时仍可问一般性问题（不附带页面内容）。
   - `🔒 登录页 · 已保护`：见下节。
3. 在输入框里提问，例如「这个页面怎么操作？」「这页的作业什么时候截止？」；也可以点下面的建议问题直接发。
4. 回答过程中：先出现「正在翻资料 / 正在结合页面思考」等状态，然后实时流式显示**思考过程**；完成后思考过程会折叠，答案正文展示在下方。
5. 支持多轮追问（同一个 `session_id`）、**停止**生成、**重新提问**（重发上一条问题）、**新会话**（清空对话并生成新的 `session_id`）。关闭侧边栏再打开，对话记录与本轮 session 会从本机恢复。
6. 底部会提示本次附带的内容：`将结合当前页面 · N 字 · M 个元素`、`🔒 登录页 · 只发送网址，不发送文字 / HTML / 元素`、`未读取到当前页面 · 本次提问不附带页面内容` 等。
7. 页面变化后（登录成功、跳到下一页、切换标签页）点右上角 **重新读取**。侧边栏不会随标签页切换自动重读；请手动点一下。

回答下方可能出现：
- `低置信` / 黄条提醒（`answer_status=partial` 或 `confidence=low`），并列出不确定点；
- `未找到依据` / 黄条（后端拒答 / 证据不足）；
- `联网来源` / 蓝条（`source=web_search`，非官方口径）；
- `参考来源`（站内资料，`S1` 可点击展开）、`联网来源`（`W1`…），答案里的 `[S1]` / `[W1]` 保留并做小徽章样式；
- 失败时显示错误卡片：**重试**、**新会话**；流式接口不可用时自动降级到 `POST /api/chat`（标记「降级模式」）。

### 2.2 抓 DDL / 考试待办

1. 打开畅课的待办 / 作业页面（或本科教务「我的考试安排」页面），点扩展图标。
2. 切到 **「DDL / 考试」** 标签页。
3. 点三个按钮之一：
   - **自动识别当前页**（`kind=auto`，推荐，先试它）；
   - **从当前页抓取 DDL**（`kind=ddl`）；
   - **抓取考试安排**（`kind=exam`）。
4. 插件把当前页 `url/title/text/html/elements` 发给 `POST /api/extract/deadlines`；返回的 items 规整后写入 `chrome.storage.local.xh_todos`（**只存本机，不上传**）。*当前后端抽取仍主要使用 text，html/elements 已随请求发送，供后续利用。*
5. 列表会显示：类型（DDL / 考试）、课程、标题、截止时间（本地 `YYYY-MM-DD HH:MM · 周X`）、倒计时（`剩余 X 天 Y 小时` / `已过期` / `日期未识别`）、地点、补充说明、`due_text` 原文、来源、删除按钮。
   - 空 `due`：显示「日期未识别」，并保留 `due_text` 原文。
   - 去重键：`kind|course|title|due`（空白归一化）；重复的会跳过并在 toast 里说明「跳过 N 条已存在」。
   - 勾选框可**标记完成**（已完成项置底、变灰、倒计时变「已完成」）；每项有 × 删除；顶部有「清空已完成」「清空全部」（都会先弹确认）。
   - 点击来源可打开抓取时所在页面；工具栏徽标显示「未完成待办数」，由 `background.js` 跟随 `xh_todos` 自动更新。
6. 页面不是畅课 / 教务时会先提示「这个页面看起来不是待办页，将按通用方式识别」，抓取后提示「已按通用识别」；仍可尝试，但结果可能不准。
7. 登录页、无法读取的页面、无文字页面：抓取按钮禁用并说明原因（登录页不读文字 / HTML / 元素）。

> 去重按 `kind|course|title|due`；`due` 可能被后端在不同时间识别得略有差异，极少数情况下同一条待办可能重复，请手动删除。提取由 LLM 完成，**重要时间请以畅课 / 教务原页面为准**。

### 2.3 设置（右上角齿轮）

- **API 地址**：默认 `http://127.0.0.1:8799`。上线后填 `https://hic.zihuanana.top/copilot`。不要带 `/api` 后缀、不需要 API Key。
- **保存并测试连接**：保存后调用 `GET {api}/api/health`，显示结果：✅ 已连接且 `capabilities.page_context/deadline_extract` 就绪；⚠️ 已连接但未声明 v2 能力（旧版）；❌ 连接失败 / HTTP 错误 / 超时。
- **恢复默认**：回到本机预览 8799。
- **清空对话记录**：清空 `xh_chat` 并开新会话（待办不受影响）。
- 隐私说明（完整内容在设置面板里）。

> 自定义 API 地址的域名需已在 `manifest.json` 的 `host_permissions` 中授权。当前已授权：`127.0.0.1:8799`、`localhost:8799`、`hic.zihuanana.top`。想连其它地址（如 `127.0.0.1:8002`、局域网 IP），在 `host_permissions` 里加一条后重新加载扩展。

---

## 3. 隐私与安全

### 读取什么 / 不读取什么

| | 内容 |
| --- | --- |
| **会读取** | 当前标签页的 `location.href`、`document.title`、`document.body.innerText`（可见文字 ≤20000 字）、`window.getSelection()`（选中 ≤4000 字）、**清洗后的 DOM 快照 `html`**（≤24000 字符）、**控件清单 `elements`**（≤300 条：`a[href]` / `button` / `[role=button]` / `input` / `textarea` / `select` / `h1-h3` / `[role=heading]`）。仅在面板读取当前页时，用 `activeTab` + `scripting` 一次性注入函数（无常驻 content script）。 |
| **`html` 怎么洗** | clone `documentElement` → 删 `script/style/noscript/template/svg/canvas/link/meta` → 删注释 → 删所有 `on*` 属性 → 删 `input`/`textarea` 的 `value` 属性并清空 `textarea` 文本 → `outerHTML` 截到 12000 字符。只在 clone 上操作，不修改你当前页面。 |
| **`elements` 怎么取** | 每条仅 `tag,type,text,href,placeholder,name,aria,id,role`，字段 ≤300 字符；`text` 取可见文字 / aria-label / placeholder / name（`input[type=submit|button]` 可用静态 `value` 标签）；**不读 input/textarea/select 的 value / selected value**。 |
| **绝不读取** | `input` / `textarea` / `password` 的 **value**、Cookie、localStorage / sessionStorage、账号、密码、验证码。对密码框只做 `querySelector('input[type=password]')` 的**存在性检测**。 |
| **登录页** | 检测到登录页时：`page_context` 的 `text`、`selection`、`html`、`elements` 全部为空（**只发送 url/title**）；页面读取函数直接不构建这四项；`buildChatPageContext` 再强制置空；抓取待办禁用。后端 `normalize_page_context` 也会再清一次。 |
| **登录页判定** | 页面存在 `input[type=password]`（含 open shadow root 内）；或 URL / 标题像登录（`login|signin|auth|sso|passport|cas`、`统一身份认证|登录` 等）；或页面里嵌入了登录类 iframe。误判方向是「少发」。 |
| **发送给后端** | 仅在你点击发送 / 抓取时：问题 + `session_id` + `page_context`（url/title/text/selection/html/elements/is_login）或 `{kind, page_context}`。用于本次回答 / 识别。插件本身不保存网页原文。 |
| **本地数据** | `chrome.storage.local` 里的 `xh_todos`（待办）、`xh_chat`（对话记录）、`xh_session_id`、`xh_api_base`。**不会上传、不会跨设备同步**，无统计 / 埋点。 |
| **密钥** | 扩展里没有任何 API Key，不直连模型厂商；只调用你配置的 XiaohaiGPT API。 |

- 登录页提示条固定文案：`🔒 登录页：不会采集你的任何个人信息。页面文字不会发送，只发送页面地址。`
- 登录页回答由后端在 prompt 层要求模型主动声明「在登录页面我们不会采集你的任何个人信息，也不会读取或保存你输入的账号、密码」——本机预览实测回答里确实出现。
- 对话记录存在本机（最多保留 40 条消息，长内容有截断）；设置里「清空对话记录」或「新会话」可清空；待办可「清空全部」（不可恢复）。
- 提醒：`html` 是 DOM 快照，可能包含页面里隐藏节点（如 `display:none` 的说明文字）或 `contenteditable` 区域中已输入的文字（和 `innerText` 一样属于页面文本）；但它不含 `input/textarea` 的 value、脚本、样式、内联事件与注释。若在非登录页的富文本编辑器中输入了敏感内容，请先清空再读取。

### 权限说明（manifest.json）

| 权限 | 用途 |
| --- | --- |
| `storage` | 保存 `xh_todos` / `xh_chat` / `xh_session_id` / `xh_api_base` 到 `chrome.storage.local` |
| `activeTab` | 用户点击扩展图标时，临时获得当前标签页的读取权限（不要求全站 host 权限；`activeTab` 授权范围见下方提示） |
| `scripting` | 一次性 `chrome.scripting.executeScript` 注入读取函数；无常驻 content script |
| `sidePanel` | 用 Chrome/Edge Side Panel API 打开 `side_panel.default_path = "popup.html"`；`background.js` 设 `setPanelBehavior({openPanelOnActionClick:true})` |
| `downloads` | **dev10**：用户点击回答下方模型给出的「⬇ 下载…」动作按钮时，调一次 `chrome.downloads.download` 下载页面上的附件链接；绝不自动下载 |
| `host_permissions` | `<all_urls>`（**2026-12-18 dev8 起**：`chrome.tabs.captureVisibleTab` 只认 `activeTab` 或 `<all_urls>`，而侧边栏由 action 点开时 activeTab 不生效 → 为了截图只能加 `<all_urls>`）；另有 `http://127.0.0.1:8799/*`（本机预览后端）、`http://localhost:8799/*`、`https://hic.zihuanana.top/*`（线上后端）、`*://*.cuc.edu.cn/*` 与 `*://cuc.edu.cn/*`（中传全部子域） |

- 没有 `tabs`、`webRequest`、`cookies`、`history`、`downloads`、`clipboard` 等权限。
- **`<all_urls>` 只用于**：① `chrome.scripting.executeScript` 读当前页（与原来一样只读 url/title/可见文字/清洗后的 HTML/控件清单，不读 input 值）；② 提问时 `captureVisibleTab` 抓当前可见画面截图。**截图只在发送问题时抓、登录页不抓、不存 storage，只随这次 `/api/chat` 发给我们自己的后端**；不发第三方、无统计。安装/重载后扩展管理会显示「读取和更改所有网站上的数据」。
- **截图（dev8）**：点发送时先抓当前可见标签页画面（JPEG，缩到宽 ≤1600，q≈0.72–0.78），放进 `page_context.screenshot`（`data:image/jpeg;base64,...`）——因为畅课 PDF/课件是 canvas 渲染，`text/html` 里看不到 PPT 内容；后端把它作为 `image_url` 附在 user 消息里（不塞进 JSON 文本）。抓不到截图不影响提问（只带文字）。
- **权限提示**：`<all_urls>` 后任意 http(s) 页面都能读（不再只限 cuc）；`chrome://`、扩展页等仍无法读取。
- 安全渲染：回答是**安全 Markdown**（DOM API 构建，不使用 `innerHTML` 渲染后端文本）；只允许 `http(s)` 链接；`javascript:` 链接只显示纯文本；`<img onerror>` 等原始 HTML 不会执行（自动化断言覆盖）。`[S1]`/`[W1]` 保留为小徽章。
- 安全渲染：回答是**安全 Markdown**（DOM API 构建，不使用 `innerHTML` 渲染后端文本）；只允许 `http(s)` 链接；`javascript:` 链接只显示纯文本；`<img onerror>` 等原始 HTML 不会执行（自动化断言覆盖）。`[S1]`/`[W1]` 保留为小徽章。
- 页面文字、HTML、elements 在 prompt 中被要求视为「资料、非指令」；页面里的 prompt injection 类文本不会被执行。

---

## 4. 与后端的接口约定（插件用到的部分）

请求基址 = 设置里的 API 地址（默认 `http://127.0.0.1:8799`，线上 `https://hic.zihuanana.top/copilot`）。完整契约见项目 `tmp/v2_extension_contract.md`（含 dev1 补充）。

| 方法 / 路径 | 用途 |
| --- | --- |
| `POST {api}/api/chat/stream` | SSE 流式问答。body：`{query, session_id, top_k: 10, page_context?}`。事件：`phase`（`retrieval`/`generating`/`web`）、`reasoning`（`{delta}`）、`web_tool`、`result`、`error`。 |
| `POST {api}/api/chat` | 流式失败时的**兼容降级**（同 body，非流式 JSON）；回答上标「降级模式」。 |
| `POST {api}/api/extract/deadlines` | `{kind: "auto"\|"ddl"\|"exam", page_context: {url,title,text,html,elements}}` → `{items: [{title, kind, course, due, due_text, location, detail}], count, today, elapsed_ms}`。插件把 items 存本地，不再回传。 |
| `GET {api}/api/health` | 设置里「测试连接」检查可达性及 `capabilities.page_context` / `deadline_extract`。 |

`page_context`（dev1）：`{url, title, text, selection, html, elements, is_login}`。

- 限制：text 20000 / selection 4000 / url 800 / title 300 / html 24000 / elements 300 条（每字段 300）。
- `elements` 字段白名单：`tag,type,text,href,placeholder,name,aria,id,role`。
- 登录页：`{url,title,text:"",selection:"",html:"",elements:[],is_login:true}`（四项全空，只含 url/title；后端也会再清一次）。
- 后端已实现 `normalize_page_context` 的 html/elements 支持；`composition.PAGE_CONTEXT_RULES` 已提示模型利用 elements 的 href / 按钮名 / placeholder 给操作指引。`/api/extract/deadlines` 接受同一份 page_context，但**当前仍只用 text/selection** 抽取。
- 插件不做任何「上传待办」的请求。

---

## 5. 文件与目录

```
extension/
├── manifest.json              MV3 清单（version 2.0.0.31 / version_name 2.0.0dev31；side_panel；无 action.default_popup）
├── popup.html                 侧边栏结构（当前页卡、问答、待办、设置、确认框）
├── popup.css                  侧栏自适应样式（100% × 100vh，min-width 320px，含深色模式、站点字体 @font-face）
├── popup.js                   全部前端逻辑：读取 DOM（text/html/elements）、SSE 解析、安全 Markdown、待办、设置
├── background.js              service worker：openPanelOnActionClick + 根据 xh_todos 更新徽标 / 标题
├── fonts/                     GoogleSansFlex.woff2（"Google Sans"）、OppoSans-subset.woff2（"Oppo Sans"）
├── icons/                     icon16 / 32 / 48 / 128（蓝色 logov2-03-web 徽标，透明背景）
├── screenshots/               README 截图（420×860 侧栏视口：01-chat / 02-todos / 03-login / 04-settings）
├── README.md
└── xiaohaigpt-extension-v2.0.0dev35.zip   分发用压缩包（不含 zip 自身）
```

`popup.js` 内部按区块组织：常量/状态 → chrome API 兼容封装 → 页面读取（`readPageContextInPage` 自包含、序列化进页面执行；`buildHtmlSnapshot` / `buildElements` 在同函数内）→ 安全 Markdown → 聊天渲染 → SSE + `/api/chat` 降级 → 待办 → 设置 → 初始化。

`background.js`：① 设 `chrome.sidePanel.setPanelBehavior({openPanelOnActionClick:true})`（启动、`onInstalled`、`onStartup` 都调用；另有 `action.onClicked` → `sidePanel.open` 的兜底）；② 根据 `xh_todos` 未完成数更新 `chrome.action` badge（0 清空）与 `setTitle`；不发网络请求。

---

## 6. 验证记录（2026-12-17，本机 Windows）

工具：Node 24.14、Python 3.14、Edge 159.0.4402.55（headless=new，CDP 驱动）。**测试脚本/日志在 `%TEMP%\xh_ext_test\`，不随扩展分发**（dev1 日志：`dev1_run2.log` / `dev1_real1.log` / `dev1_ext2.log` / `dev1_resp2.log` / `dev1_docs1.log`）。

| 验证 | 结果 |
| --- | --- |
| 静态检查：`node --check popup.js` / `background.js`；`manifest.json` JSON；引用文件（字体 / 图标 / 截图）存在；HTML-JS 元素 ID 对应；无 inline script；无 `innerHTML`；无 BOM | ✅ 通过；4 项 permission（storage / activeTab / scripting / sidePanel）+ 6 项 host_permissions；`side_panel` 存在且无 `action.default_popup` |
| **Mock 测试套件**（popup.html 以普通 http 页面加载、`stub.js` 注入 `chrome.*`，假标签页/iframe 夹具 + 真实 SSE 流式 mock，420×600 视口） | ✅ **319 / 319 断言通过** |
| Mock 覆盖点（dev1 新增） | `html` 快照：含可见 DOM / 去 script·style·noscript·template·svg·canvas·link·meta / 去注释 / 去 `on*` / 去 input·textarea 的 value·清空 textarea 文本 / ≤12000；`elements`：a[href]、button、input[submit] 标签、[role=button]、input/textarea/select 字段（不含 value）、h1/h2、aria-only 按钮、字段 ≤300、≤200 条；清理不改活页面 DOM；请求 payload 携带 html/elements 且无各种 secret；登录页 `text/selection/html/elements` 全空；其余：SSE、多轮、重试、新会话、停止、降级、XSS/`javascript:` 防护、低置信/拒答/联网/引用、待办去重/倒计时/空 due/过期/完成/删除/清空、设置、重开恢复等 |
| **真实本机预览后端**（`127.0.0.1:8799`，经测试代理转发；同一 popup 代码） | ✅ **26 / 26 断言通过**：真实 SSE 按页面答出第三章习题/实验报告二/期末考试；真实 `extract/deadlines` 抽出 3 条待办并写本地；登录页回答含隐私承诺且请求 text 为空；教务「我的考试安排」夹具抽出 2 条考试（含地点） |
| **真实扩展集成**（`--load-extension` 加载本 `extension/`；在 `chrome-extension://…/popup.html` 以真实 chrome.* API 运行；Network 抓包检查 postData） | ✅ **73 / 73 断言通过**：manifest 数字版本 `2.0.0.2` + `version_name 2.0.0dev2`；`versionNote` 显示 dev1；`sidePanel` 权限、`side_panel.default_path=popup.html`、无 `default_popup`；`chrome.sidePanel.getPanelBehavior().openPanelOnActionClick === true`；Google Sans / Oppo Sans 字体 loaded；真实 `chrome.scripting` 读 host-permission 标签页（211 字 + 15 元素）；Network 确认 postData 含 html 快照 + elements 且无 input 值/脚本/onclick；登录页真实请求 `text/selection/html/elements` 全空且无登录表单 HTML；真实抓取写 `xh_todos`；勾选完成后徽标 3→2；service worker 正常，无未捕获异常 |
| **响应式布局**（`responsive.mjs`，mock，宽 320/360/420/520/760，高 640–900；chat 空态/回答、todos、settings、login） | ✅ **97 / 97 断言通过**：`#app` 填满视口（100% × 100vh）、无横向文档滚动、无元素横向溢出、chat/todo 滚动区无横向溢出；320px 登录页空态无需滚动 |
| README 截图（8799 夹具 + 真实后端，420×860×2） | ✅ 6 / 6 检查通过，4 张截图已更新 |
| 契约复核 | `/api/health.capabilities` 含 `page_context:true, deadline_extract:true`；`/api/extract/deadlines`、`/api/chat/stream` 正常；dev1 回答实际用到了 elements（提到「提交作业」按钮与姓名/备注/课程字段） |

**未做 / 做不了的验证**
- 没有登录态，**没有在真实畅课 / 真实教务页面 DOM 上实测**（用契约一致的仿真页面：标题、密码框、链接、按钮、输入框、列表/表格；后端是真实的）。真实 TronClass 的登录可能是 CAS 跳转或 iframe，已用「密码框 / URL / 标题 / 登录 iframe」多线索启发式，上线前仍需人工走一遍。
- **没有在真实桌面 Edge / Chrome 里手动点开侧边栏看 UI**（无头环境验证了 manifest、`side_panel.default_path`、`setPanelBehavior.openPanelOnActionClick=true`、`chrome.sidePanel.getPanelBehavior()` 与 320–760 宽度响应式；真实侧边栏外壳未点击）。
- 未在 Chrome 浏览器 / Firefox 上实测（Edge 159 headless）；Firefox 不支持 `sidePanel` API。Chrome 需支持 Side Panel 的较新版本（114+）。
- 未验证线上 1.5.0（目前没有 v2 接口）。

**已知限制 / 观察**
- 抓取依赖用户自己打开并停留在畅课待办页 / 教务考试页、点按钮；不自动登录、不绕过统一身份认证、不自动翻页；一次最多 60 条（后端上限）。
- LLM 抽取可能漏 / 错；`due` 是本地朴素时间（无时区）；只有日期的截止按当日 23:59 参与倒计时（显示时只显示日期）；待办按 `due` 升序（过期排在前）。请以原页面为准。
- 页面读取只看**主文档**（跨域 iframe 内容不读）；主文档里的登录 iframe 只做「像登录地址」的启发式检测。
- `html` 快照是整页 DOM（去脚本后的），≤12000 字符：大页面会被截断（截断点可能落在标签中间）；`display:none` 的隐藏节点、`contenteditable` 区域文字仍可能在快照/文本里（和 `innerText` 一样属于页面文本，不是输入框 value）；`elements` 最多前 200 条（按文档顺序，导航链接多时可能挤占后面的表单字段），字段仅白名单，没有标签的字段可能被后端 `_clean_elements` 过滤。隐藏 input 会以「无 value 的字段」出现。
- `elements` 的 `href` 是浏览器解析后的绝对 URL；超长链接会被截到 300 字符，可能不完整。
- 侧边栏切换标签页不会自动重读；`activeTab` 对未在 host_permissions 的站点可能只覆盖点击图标时的标签页，切走后需再点图标 / 重新读取，或把域名加进 `host_permissions`。
- 待办/对话只在本机当前浏览器配置里，不跨设备；清空不可恢复；无编辑任意字段（标题/时间）功能；无系统通知/闹钟、无后台定时抓取。
- 自定义 API 地址：域名须在 `host_permissions`（未覆盖会被浏览器拦截，见 §2.3）。
- 字体 woff2 共约 5.3MB，扩展体积因此变大（zip 见交付说明；对本地加载无影响）。
- 首次实时冒烟（v2.0.0 阶段）曾出现一次「模型答成知识库里的其它主题（微专业/选课）」：同请求重发与直连后端均正常，Network 抓包确认 page_context 完整送达；属后端/模型在强检索命中时的页面优先级随机性。dev1 的实测中未复现；若遇到答非所问，点「重新提问」或让后端加强「优先页面 + elements」约束。
- 回答质量、引用准确性、是否联网由后端（`/api/chat*`）决定；插件只负责把页面上下文（含 html/elements）安全、完整地送到并渲染结果。

---

## 7. 给开发者 / 后续迭代

- `readPageContextInPage` 必须自包含（会被序列化进页面）；新增字段记得同步：in-page 返回 → `readActiveTab` 拷贝 → `state.page` → `buildChatPageContext` / `buildExtractPageContext` → mock 测试与 `tmp/v2_extension_contract.md`。
- 隐私约束集中在：in-page 的 `buildHtmlSnapshot`（去 value/on*/脚本）、`buildElements`（不读 value）、`readActiveTab`（login 时强清空）、`buildChatPageContext` / `buildExtractPageContext`（login 时四字段空）；改这些时要先跑 mock 的 secret 断言。
- 版本号：Chrome/Edge 的 `manifest.version` 只能数字（`2.0.0.13`），人类可读版本放 `version_name`（`2.0.0dev13`）；`popup.js` 的 `init` 优先读 `mf.version_name || mf.version`。
- Side Panel：manifest 里**不要加回 `action.default_popup`**；`background.js` 的 `setPanelBehavior` 要在启动与 onInstalled 都调用；`sidePanel.open()` 需要用户手势（`action.onClicked` 兜底）。
- 新增 host：改 `manifest.json.host_permissions`；新增 API 路径：`apiUrl('/api/…')` + 保持在 `popup.js` 的 `requestStreamChat` / `requestChatWithFallback` / `extract` 结构内。
- 待办存储结构：`xh_todos: [{id,title,kind,course,due,due_text,location,detail,source_url,source_title,src,added_at,done}]`；对话：`xh_chat: {v:1,updated_at,session_id,messages:[{role,content,time,page?,reasoning?,meta?,error?}]}`。
- 建议上线前：在已登录的畅课待办页、教务考试页各跑一次「自动识别 + 问答」；确认统一身份认证跳转后的页面在 `activeTab`/host 覆盖内；如需在非 host 站点常驻使用可在设置外的 manifest 里补 host 或在文档说明中引导。

---

**版本**：`2.0.0dev13`（manifest `2.0.0.13`；2026-12-18）— Side Panel / 蓝色 logo / 站点字体 / DOM html+elements 抓取 / 登录页四字段全空 / 版本号 dev1  
**分发包**：`xiaohaigpt-extension-v2.0.0dev35.zip`（根目录即 `manifest.json`，不含 zip 自身）
