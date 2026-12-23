# NB 开发进度

## 接续基线（2026-12-21）

- 分支 main，HEAD d4495e3；`DEV_PROMPT.md` 为已有未跟踪文件，保留。三份 Space 方案及本地原始需求已读取；本次约定 C 为预存案例，不做实时预测。
- `python3 -B -m unittest -v test_app`：4 项通过，HTTP 测试在创建本地监听 socket 时被当前沙箱以 `PermissionError: Operation not permitted` 拒绝；不等于应用功能通过或失败。
- Python 可导入 PyMuPDF；Node v22.23.0；Tesseract 可见 eng、chi_sim。未验证 OCR 准确率或模型连接。历史数据与 PDF 保留。
- T01 部分通过：环境依赖已检查，真实模型、扫描与浏览器链路尚待实测。T02 待做：React / FastAPI、迁移和启动工具未完成。T03 进行中：现有事件在结束时拼接，不是实时事件。T04 受阻：本环境禁止监听端口，真实浏览器、断网冷启动及截图尚未验收。
- T05–T16 待做；V01–V12 均未验收。不得将历史记录或模拟测试当成真实端到端验收。

## 本次增量：T03 事件持久化基础（部分通过）

- `execution_runs` 保存输入快照和运行状态；`execution_events` 以事务分配每次运行的递增序号。精读在 PDF 解析和云模型调用前后写入事件，异常写失败终态；历史 `readings` 和 `workflow_events` 结构保留。
- `execution_events(run_id, after)` 支持按序号读取；终态后拒绝写入。事件摘要不保存异常原文。当前仍是同步 `/read`，没有 SSE、前端订阅、重连、attempt、取消或恢复；不能算 T03 完成。旧历史记录无新事件，未迁移。
- 验证：`python3 -B -m unittest -v test_app`，7 项中 6 项通过；HTTP 测试因沙箱禁止监听本机 socket 而报 PermissionError。`git diff --check` 通过。T01/T04 的真实模型调用、浏览器和离线验收未执行。
- 下一步：在临时数据库中补充运行生命周期、异步执行和 SSE（提交后发布、Last-Event-ID 续接），前端接入后，在允许监听回环端口的环境重新运行 HTTP 和浏览器验收。保留原始 `/read` 兼容与历史数据，不要把现有事后生成的旧步骤当作实时事件。
- 工作树：`app.py`、`test_app.py` 已修改，`docs/dev-progress.md` 新建；原有未跟踪 `DEV_PROMPT.md` 保留。尚未提交；当前环境对 `.git` 只读。

## QA 修复接续（2026-12-21）

- QA 阻断 1 部分修复：拒绝结论中未出现在对应原句的数字，显示所有结论为待人工核对；此规则不能核实单位、组别或数字语义，仍不能视为完全解决。新增数字冲突和一致样例的模拟模型测试。
- QA 阻断 2 代码修复：每次渲染检索列表均清除已选论文；尚未执行浏览器请求头回归，不能标记已验收。
- QA 高优先级 4：findings 非数组或包含非对象时返回可恢复错误；模拟模型结构测试通过，HTTP 层尚未复测。
- 验证 `python3 -B -m unittest -v test_app.ReadingTests.test_model_structure_and_numeric_conflicts test_app.ReadingTests.test_reading_persists_verified_quote_and_page`：2/2 通过；`git diff --check` 通过。以上均为模拟测试。
- 未完成：混合页 OCR、章节完整覆盖、单位及组别冲突、HTTP/浏览器回归、M1–M4 全部交付。下一步优先补充单位与组别证据校验及浏览器验证，再推进异步事件与 SSE。当前 `.git` 只读，未创建提交。

## Mac → 云端接续点

- 分支 `codex/mac-qa-handoff`，基于 d4495e3。包含 T03 持久化基础和上节 QA 修复。早期记录中的“未提交”和监听失败是当时状态。Mac 复跑 8/8 通过，含使用模拟检索和模型的 HTTP 测试。QA 报告记录修复前的验收结果，后续修复尚需回归。
- 云端空目录可运行 `git clone --branch codex/mac-qa-handoff https://github.com/ripvan-winkle/computational-pharmacy.git`，进入仓库。已有克隆先检查工作区和分支，保留本地修改，再获取并切换到交接分支。不要从旧 main 重新实现。
- 在仓库根目录运行 `python3 -m venv .venv`、`.venv/bin/python -m pip install -r requirements.txt`、`.venv/bin/python -B -m unittest -v test_app`。启动用 `.venv/bin/python app.py`，使用本机 127.0.0.1:8765。SQLite 自动初始化。扫描样例另需 Tesseract、eng、chi_sim 及正确的 TESSDATA_PREFIX。
- 云端没有 Mac 的 .env、历史库、PDF、截图或原始需求附件属于预期。继续做混合页 OCR、数字与单位组别校验、选文请求头及异常 HTTP 回归、T02–T04 与后续任务。使用临时库、生成的测试 PDF 和明确标注的模拟响应。真实模型仅用安全注入的后端配置或留待 Mac 复验。缺凭据只阻塞对应验证。
- 每个可验证增量都更新本文件、测试并提交到开发分支，具备权限时同步远端并核对提交号。工作区切换前确认远端可恢复。不要提交本地材料或密钥。

## M1-R1：证据状态（2026-12-22）

- 基线 `628d717`，工作区干净，创建 `codex/m1-recovery`；基线 `python3 -B -m unittest -v test_app` 8/8 通过。
- 引文匹配与结论可靠性分开记录：匹配引文的模型结论统一标记 `needs_review`，界面明确提示人工核对；数字不在引文中仍拒绝。单位、组别和数字对应关系未实现自动判定，不能声称自动核实。
- `python3 -B -m unittest -v test_app.ReadingTests.test_model_structure_and_numeric_conflicts test_app.ReadingTests.test_matching_quote_does_not_verify_semantics test_app.ReadingTests.test_reading_persists_verified_quote_and_page`：3/3 通过，模拟模型及临时库；含不同单位、组别互换、数字错误对应和一致例子。真实模型与浏览器未测。

## M1-R1：HTTP 异常回归

- `python3 -B -m unittest -v test_app.ReadingTests.test_http_bad_model_responses_and_pdf_recover` 通过：临时库及模拟模型下，findings=null、[null]、模型非法 JSON、损坏 PDF 均返回 400 和错误文本，错误报告未落库，随后有效请求返回 200。未调用真实模型。

## M1-R1：扫描混合页 OCR

- 对含大幅图片的文字页启用区域 OCR，保留原有文字；OCR 失败页单独标注并在界面提示正文可能缺失。OCR 引文仍为文本块定位，不能声称逐字定位。
- `python3 -B -m unittest -v test_app`：12/12 通过。含合成英文扫描、扫描正文加文字页码、合成中文扫描和模拟 OCR 失败，页码与块坐标有界。Tesseract 发出语言模型参数兼容警告但完成识别；未测试真实复杂排版、旋转页或 10 处引文定位。
- 图片面积阈值是启发式，较小扫描区域或矢量轮廓可能漏读，仍需真实论文与更多版式验收。

## M1-R1：浏览器选文隔离

- `NB_BROWSER_TESTS=1 python3 -B -m unittest -v test_app.ReadingTests.test_browser_selection_isolation`：本机 Chromium 通过，临时库、合成 PDF、模拟检索与模型；先选 39377163，再切换到 42 历史列表并独立上传，实际请求无旧 PMID/run_id、报告无选文；选 42 后切换新检索，选择 77 上传，请求头与报告来源一致。独立精读按钮亦清除选中状态。首次沙箱内启动 Chromium 被 macOS 权限拒绝，沙箱外执行通过。
- 此验证不代表真实 PubMed、真实模型或完整 M1 端到端验收；测试依赖已安装的 Playwright 和 Chromium，默认跳过，显式设置环境变量启用。

## M1 T03：异步事件接口增量（部分通过）

- 新增 `POST /executions`：接收 PDF 后创建运行并在线程中执行；`GET /executions/{id}/events` 以 SSE 返回已持久化事件，支持 Last-Event-ID 续传。保留原同步 `/read`。修复了读事件和终态提交之间的竞态，避免遗漏终态事件。
- `python3 -B -m unittest -v test_app.ReadingTests.test_async_execution_stream_and_resume`：通过；临时库及模拟模型，阻塞模型期间确认 analysis/running 已持久化，续传序号 3、4、5，重复读取无重复报告。不是浏览器实时验收。
- 前端尚未接入、刷新恢复、错误细节、心跳、进程重启中断恢复、取消、attempt、真实模型及并发压力未完成；不能将 T03 标为通过。当前异步失败仅发脱敏通用事件。

## M1-R1 追加修复：中文数字

- 修正数字提取时汉字紧邻数字被 `\w` 排除的问题；包含英文引文加中文结论、中文引文、多位数、小数百分比的冲突与一致样例。冲突项过滤，一致项仍需人工核对；不代表单位、组别和数字语义自动核实。
- `python3 -B -m unittest -v test_app.ReadingTests.test_chinese_adjacent_numbers_and_percentages test_app.ReadingTests.test_model_structure_and_numeric_conflicts test_app.ReadingTests.test_matching_quote_does_not_verify_semantics`：3/3 通过，模拟模型。

## M1 T03：浏览器事件流和中断恢复（部分通过）

- 前端上传改为异步执行，展示持久化 SSE 事件；刷新用本地执行 ID 恢复，不重复提交，成功或失败主动关闭 EventSource。身份不匹配继续允许人工确认重试。报告加载失败时保留 ID 供刷新恢复。
- 同一数据库通过本机文件锁限制单服务；启动时将此前残留 running 任务标记为中断失败。该恢复只在主程序启动路径运行，运行时杀进程恢复尚未做真实进程级测试。
- `NB_BROWSER_TESTS=1 python3 -B -m unittest -v test_app`：17/17 通过，含本机 Chromium、临时库及模拟模型；验证刷新后仅一次模型调用、成功/失败各关闭事件流、选文隔离、重启恢复逻辑与锁。OCR 环境有 Tesseract 参数警告。
- 未完成：真实模型、真实浏览器在线及离线冷启动验收；SSE 心跳、attempt、并发及取消；报告完成后仍显示旧版合成事件，实时与回放尚未共用渲染。T03 仍为部分通过。

## M1 T03：现场与回放事件一致（部分通过）

- `/readings` 对有执行记录的报告返回实际持久化事件；现场与回放共用事件渲染，旧记录无执行事件时仍显示原历史步骤。原报告数据未迁移或覆盖。
- 首次前端回归因 JavaScript 分号遗漏失败，已定位修复。`NB_BROWSER_TESTS=1 python3 -B -m unittest -v test_app.ReadingTests.test_browser_refresh_resume_and_stream_close test_app.ReadingTests.test_browser_selection_isolation test_app.ReadingTests.test_http_workflow_and_offline_replay` 修复后 3/3 通过；增加现场与逐步回放事件文本一致的浏览器断言并单独复测通过。均为临时库、模拟模型，真实离线场景仍待验证。

## M1 T03：失效执行 ID 与断线恢复

- EventSource 永久关闭时退出恢复、提示重新提交并释放按钮；可重连错误继续等待浏览器重连。清除执行 ID 时先比对，避免旧任务删除其他标签页写入的新 ID。
- `NB_BROWSER_TESTS=1 python3 -B -m unittest -v test_app.ReadingTests.test_browser_invalid_run_and_temporary_disconnect`：通过。真实 Chromium、临时库、模拟模型：不存在的 UUID 返回 400 后释放按钮、不自动提交；拦截并中断首个 SSE 连接后自动重连并成功完成，仅一次模型调用；旧 ID 清理不删除新 ID。并发标签页完整交互及真实网络故障仍待独立验收。

## M1：分析覆盖提示

- 新报告记录提取文本块总数、实际发送块数、超长截断块数及每块字符上限；界面明确这些数字不代表完整全文覆盖。旧报告保持兼容。修正未超过 100 块但单块超过 2000 字符时未标记截断的问题。
- `NB_BROWSER_TESTS=1 python3 -B -m unittest -v test_app.ReadingTests.test_coverage_reports_block_limit_and_per_block_clipping test_app.ReadingTests.test_browser_selection_isolation`：2/2 通过，临时数据及模拟模型；不代表已实现全文分段或 T08。

## M1 T02：数据库版本和健康检查（部分通过）

- SQLite 新增版本 1 标记和更高版本保护；旧库增量建表并保留记录，新增不依赖密钥的 `/health`。README 补充停止、备份与副本迁移说明。
- `python3 -B -m unittest -v test_app.ReadingTests.test_legacy_database_migration_preserves_history test_app.ReadingTests.test_http_workflow_and_offline_replay`：2/2 通过，临时旧结构库中数据保留、重复打开不重复记录、更高版本拒绝。未在真实历史库执行迁移；React、TypeScript、Vite 和 FastAPI 迁移仍未完成，T02 部分通过。

## M1 T03：页面刷新保护

- 页面离开期间忽略旧 EventSource 的错误和消息，避免旧页面在卸载时清除仍需恢复的 ID；恢复显示时重置标志。卸载时的 CLOSED 是否是 Lead 所见间歇问题的唯一根因尚未证明。
- `NB_BROWSER_TESTS=1 python3 -B -m unittest -v test_app.ReadingTests.test_browser_refresh_before_first_event test_app.ReadingTests.test_browser_refresh_resume_and_stream_close test_app.ReadingTests.test_browser_invalid_run_and_temporary_disconnect`：3/3 通过。首例服务端确定性延迟首个 SSE 响应，刷新后恢复同一 ID、只调用一次模拟模型；其余覆盖已收到事件后刷新、失败关闭、失效 ID 和临时断线。真实模型间歇问题仍需 Lead 独立复验。

## M1 T02：FastAPI 候选接口（部分通过）

- 新增 `api.py` 作为 127.0.0.1:8766 并行迁移入口，沿用原页面和本地数据库，包含搜索、异步执行、SSE 续传、历史、页图、健康检查和旧 `/read` 兼容；同一数据库由单服务锁保护。原 `app.py` 启动入口未切换。依赖在 `.venv` 安装并将版本记录到 requirements.txt。
- `.venv/bin/python -B -m unittest -v test_api`：2/2 通过；临时库、合成 PDF 和模拟模型，包含实际回环 HTTP 在模型阻塞时收到 SSE、续传、失败恢复、旧接口和历史。另 `.venv/bin/python -B -m unittest -v test_app test_api` 在最终小改前为 22 项通过、其中 4 项浏览器测试跳过。
- 当前为候选迁移，尚未验证真实浏览器完整链路、真实网络/模型或离线冷启动；React/Vite/TypeScript 尚未迁移，T02 未完成。真实库未迁移。依赖版本已固定，尚未单独审计跨平台安装。

## M1 T02：React / TypeScript / Vite 候选页面（部分通过）

- 新增 React/TS/Vite 页面，与 FastAPI 候选服务对接，覆盖检索、选文、上传、实时事件、刷新恢复、证据定位与历史回放；构建后候选服务提供本地静态资源，未构建时回退旧页面。保留原入口及旧页面，不切换默认服务。
- `cd frontend && npm run build` 通过；`NB_BROWSER_TESTS=1 .venv/bin/python -B -m unittest -v test_app test_api`：24/24 通过，含旧页面浏览器回归和 React/FastAPI 本机 Chromium 链路（临时库、合成 PDF、模拟检索与模型），覆盖 analysis 时刷新、仅一次调用、原文高亮及回放。Tesseract 仍有语言参数警告。
- 新增 requirements-dev.txt 与 README 安装 Chromium、构建和完整测试命令。首次 npm 安装因原默认缓存权限不足失败，使用 /private/tmp 缓存成功；没有更改系统缓存。未验证真实模型、候选 React 断网冷启动、旧真实库迁移、React 各项异常和所有原页面交互；T02/T04 仍为部分通过，等待独立验收。

## M2 T05：PubMed 摘要分级（部分通过）

- 检索增加 PubMed XML 摘要读取，区分摘要、仅题录与历史记录摘要状态未知；缺失记录或 XML 格式错误明确报错，不冒充全文。两套界面均支持查看摘要。
- 单元与浏览器相关回归 3/3 通过；真实公开 `39377163[uid]` 返回摘要长度 1901 字符。首次沙箱内连接遇 TLS EOF，沙箱外重试成功。筛选、去重、完整材料分级和复杂文献类型仍未验收，T05 部分通过。

## React：新任务与回放结果隔离

- 更换文件或发起新读取时清除现场旧报告、页图、高亮、覆盖和事件，历史仍保留；执行期间查看回放不被新结果完成时自动覆盖。回放上一步隐藏原文和高亮，前进需重新点开，退出也清除定位。
- `cd frontend && npm run build` 通过；`NB_BROWSER_TESTS=1 .venv/bin/python -B -m unittest -v test_api.ApiMigrationTests.test_react_candidate_workflow_and_replay` 通过：临时库、模拟模型，覆盖 A 成功后 B、执行中查看 A、损坏文件失败不残留旧结果、回放退/前/退出、从回放发起新任务及历史仍可访问。首次测试因定位器命中两个错误文本而失败，已修正测试定位后通过；真实模型需独立复验。

## M2 T05：去重与列表筛选（部分通过）

- PubMed PMID 按原顺序去重；React 候选页面支持按题名、期刊、日期或 PMID 筛选当前列表，切换检索和历史列表时清空筛选。历史列表由 run_id 保持版本。
- `cd frontend && npm run build` 通过；`NB_BROWSER_TESTS=1 .venv/bin/python -B -m unittest -v test_app.ReadingTests.test_pubmed_abstract_and_metadata_levels test_api.ApiMigrationTests.test_react_candidate_workflow_and_replay`：2/2 通过，模拟数据与临时库。原旧页面未加筛选；完整 T05 尚需真实多条记录及边界验收。

## React：选文上下文隔离与可辨识错误

- 选择论文、切换检索或转独立精读时清理旧报告、定位与待上传文件，历史可回看；执行或检索期间锁定选文/检索和上传，避免迟到结果落入新选文上下文。回放入口不锁定。
- 安全白名单向事件传递可辨识的损坏/加密/超限 PDF 等错误，其余异常仍脱敏；界面不再重复“精读未完成”。
- `cd frontend && npm run build` 通过；`NB_BROWSER_TESTS=1 .venv/bin/python -B -m unittest -v test_api.ApiMigrationTests.test_react_candidate_workflow_and_replay test_app.ReadingTests.test_failure_is_recorded_without_leaking_exception` 2/2 通过；追加错误文本断言单独复测通过。临时库、模拟模型；覆盖新选文清理页图及待上传文件、执行中禁选其他论文、回放可访问、损坏 PDF 可辨识且不泄露异常。真实模型待独立验收。

## M2 T05：筛选反馈补修

- React 筛选忽略首尾空格，显示当前可见/总记录数、无匹配提示和清空按钮；占位提示补充日期。
- `cd frontend && npm run build` 及 `NB_BROWSER_TESTS=1 .venv/bin/python -B -m unittest -v test_api.ApiMigrationTests.test_react_candidate_workflow_and_replay` 通过；模拟双条记录验证空格匹配、零匹配、计数与清空，真实多条数据待独立复验。

## PDF.js 候选增量：未完成、未提交

- 工作区基于 `5d538a3`，新增本地 PDF.js 阅读器及 `/document/{id}` 接口，支持页面渲染、缩放、已有坐标高亮；坐标或页面比例不匹配时提示人工核对。代码及依赖变更仍未提交，勿作为验收版本。
- `cd frontend && npm run build` 通过（打包体积警告）；`.venv/bin/python -B -m unittest -v test_api.ApiMigrationTests.test_search_execution_events_and_history test_api.ApiMigrationTests.test_real_http_stream_before_model_finishes` 2/2 通过；增加原文件内容一致、非法或缺失文档 404 的接口断言并单独通过。均为临时库和模拟数据。
- Chromium 测试首次执行时缩放断言读取过早而失败，修改测试等待缩放显示后，复测因自动审批额度耗尽未执行。尚未验证实际高亮对齐、旋转/裁剪/OCR，三类版式 10 处引文和离线浏览器资源均未验证；不得宣称通过。不要把未验证的代码提交或推送。

## PDF.js：切页防护与合成定位回归（未提交）

- 画布按文档、页码、缩放变化重建；新画布渲染完成前隐藏，高亮仅在当前渲染完成后展示，避免等待或失败时显示前页像素。快速切换、缺页与附件缺失的真实浏览器行为尚未验证。
- `.venv/bin/python -B -m unittest -v test_quote_layouts test_app.ReadingTests.test_ocr_scan_and_mixed_page test_app.ReadingTests.test_ocr_chinese_scan`：4/4 通过；合成三页文本含一页旋转，共 10 个插入位置，验证原始文本坐标与独立搜索结果重叠；同一文本块内重复句拒绝句级定位。OCR 为已有合成英文、混合页、中文样例，Tesseract 有参数警告。三页只是合成文本版式，不能替代三类真实版式的 10 处浏览器人工预标验收，也未覆盖扫描页视觉坐标。
- `cd frontend && npm run build` 通过；静态检查构建入口、CSS 和应用源码未发现外链，PDF.js worker 被打包为本地文件。未监控运行时网络请求，不能视为离线冷启动通过；PDF.js 引文高亮、缩放、裁剪、旋转及多语字体资源仍待真实浏览器验证。
- 相关改动保留在工作区，未提交、未推送。因自动审批额度限制，浏览器复测尚不可执行；不得绕过。

## T08 分段规划与定位补测（工作区未提交）

- 新增未接入产品路径的分段规划与注入式批次执行基础：保留页码、块号、字符偏移及顺序，限制每段/批字符数；模拟失败时记录失败批次而不暴露异常。仍未接入真实模型或报告，因此产品仍按原前 100 块策略运行，不能宣称全文分析完成。尚需章节识别、限额/成本策略、逐批事件、失败重试与实际覆盖、引用校验和完整报告。
- 补合成双栏四处、旋转+裁剪 PDF 的最终 report.rects 坐标验证；README 完整测试命令加入 test_quote_layouts。该测试使用合成文件和模拟模型，未验证真实版式、PDF.js 浏览器视觉或三类真实论文 10 处。
- `.venv/bin/python -B -m unittest -v test_app test_api test_quote_layouts`：31 项中 26 通过、5 项浏览器测试跳过；Tesseract 参数警告仍在。全部变更未提交，包含先前 PDF.js 工作区；浏览器复测受自动审批额度限制，未绕过。

## T08：分段结果契约与持久化（未接入产品）

- 批次规划执行区分 success、no_evidence、invalid_output、call_failed、not_processed，并按状态统计批次和字符数；每段记录页码、块号、起止偏移，不把部分失败描述为整页失败。输出必须是引文属于本批文本且带 claim、quote、chunk_id 的列表，空列表为无证据；不保存其他响应字段或异常内容。
- 提前在临时数据库持久化所有 not_processed，调用前标为 in_progress，完成后逐批保存结果；同一 run_id 有记录时拒绝再次执行，避免盲目重复调用。中断后 in_progress 表示调用结果未知，不是可直接重试的证明；尚未实现恢复、逐批重试或外部服务幂等。
- 分段契约的 4 项定向回归通过，覆盖无证据、None、错误引文、局部与全部失败、未处理、异常脱敏、中断和禁止重复调用；首次局部失败测试因样例分批预期错误失败，修正输入后通过。`.venv/bin/python -B -m unittest -v test_app test_api test_quote_layouts`：33 项中 28 通过，5 项浏览器跳过，脱敏测试日志 `/private/tmp/nb-regression-last.log`。
- 尚未接入真实模型、执行事件或完整报告，也未验证模型输出的科学语义；不代表 T08 完成或全文覆盖。工作区未提交。

## T08：批次结果证据门禁补修（未接入产品）

- 新旧分析共用数字冲突检查；批次结论必须非空，引文去除首尾空白后至少 8 字符、原文匹配且数字不冲突。通过项仅标引文匹配、结论待人工核对，不声称语义已核实。
- 混合有效/无效输出采用整批 `invalid_output`，不保存任何该批要点；空列表才是 `no_evidence`。因此不会把有问题的结果计为成功，但需要后续设计有授权的批次修复和重试。
- 定向 5/5 通过，含空结论、空格引文、中文 9999/20 冲突及各自与有效项混合；完整 `.venv/bin/python -B -m unittest -v test_app test_api test_quote_layouts` 34 项中 29 通过、5 浏览器跳过。模拟数据和临时库，未真实调用模型；工作区仍未提交。

## T08：受限实验性分段产品路径（未提交）

- 旧路径过滤空白结论：空串/纯空格单独无有效结果，混合时仅过滤空白并保留有效要点。Lead 已独立复验。
- 新增默认关闭的实验性 `NB_BATCH_LIMIT=1..10` 运行路径：分段调用有上限，逐批保存精确段范围/状态并产生事件；返回成功引文并在报告列出成功、无证据、失败、无效和未处理范围。全部失败无报告，部分失败明确标截断；不自动重试。该模式可能产生多次云模型调用及费用，README 有说明，不影响默认路径。
- 合成 PDF/模拟模型覆盖完整、无证据、局部失败与未处理、全部失败无报告、事件顺序和调用次数；定向3/3通过。`cd frontend && npm run build` 通过；`.venv/bin/python -B -m unittest -v test_app test_api test_quote_layouts` 共37项，32通过、5浏览器跳过。
- 尚未实际调用真实模型、验证 SSE 浏览器及离线 UI，未实现章节识别、完整十部分报告或重试/取消；处理所有提取文本不等于完整读取 PDF、准确结论或 T08 完成。所有增量与 PDF.js 改动仍未提交；浏览器复测仍受自动审批额度限制。
- 后续静态审查修正 React 回放提前显示覆盖/批次信息：仅在报告步骤可见时显示；TypeScript/Vite 构建通过，浏览器验收仍待恢复。

## T08：覆盖展示及模型响应分类补修（未提交）

- 模型响应已到达但 JSON、结构或 findings 格式无效时归类 invalid_output；网络/超时归类 call_failed。全部无证据与存在服务失败/无效输出使用不同脱敏终态提示，两者均不生成报告。
- React 与旧页面在分段报告中展示总批次和各状态批数/字符数，不再错误显示“仅分析前100个文本块”；旧版非分段截断记录保留原提示。
- 经模拟 `urllib.request.urlopen` 的实际产品路径验证 success/no_evidence/null/非法 JSON/超时依次分类正确、5 次调用、异常脱敏；独立验证无证据和服务失败的事件提示不同。定向 4/4，非浏览器全套 39 项中 34 通过、5 浏览器跳过。React 构建及旧页面 JS 语法检查通过；两套界面真实浏览器展示及真实模型仍未验收。工作区未提交。

## T08：十部分证据报告骨架（工作区未提交）

- 对新报告生成固定十部分：模型可对有效引文提出分类，未知分类归入信息卡；超过50字符的总结不强行截断，归入信息卡。各要点保留 finding 索引、原句和页码，状态为待人工核对；无可核对要点的部分显示材料不足，不推断论文未报告。React 候选页面支持分节展示及复制 Markdown；旧历史无 sections 时兼容平铺。Markdown 包含分析覆盖、未读取/OCR 失败页和证据引用。
- 有限批次无证据且仍有未处理批次时，终态明确“已处理范围未发现可核对要点，另有 N 批未处理”，不保存报告。
- 定向3/3和后续完整 `.venv/bin/python -B -m unittest -v test_app test_api test_quote_layouts` 41项中36通过、5浏览器跳过；React TypeScript/Vite 构建通过。测试为合成数据、模拟响应；模型分类仅供人工核对，不保证分类或结论正确。
- 这是报告骨架，不是完整 T08：尚无结构化关键结果表、数字/统计语义核查、章节级材料不足/未报告/读取失败的充分区分、逐节质量控制、真实模型和复制按钮的浏览器验收。旧原生页面仍平铺，历史报告不自动生成 Markdown。批次限制与默认关闭不变；全部工作区变更未提交。
- 补充空节区分：当批次未全部完成、存在未读页或 OCR 失败时标记 source_incomplete 并提示无法判断；否则提示材料不足且不能推断论文未报告。定向2/2通过、React构建通过；该状态按整份材料范围判断，不等同定位到特定章节的读取失败，仍未完成章节级覆盖。

## T08：总结去重、来源与结果表（工作区未提交）

- 跨批同一文本块的相同结论与引文去重；总结整节累计不超过50字符，重复或超限的其他证据归入信息卡，不截断结论。不同页或文本块的证据保留。
- Markdown 包含文件名（去路径）、本地文档 ID、可用论文题名/PMID/规范 PubMed 链接、身份核对状态，以及中文批次覆盖状态；不写入本机绝对路径或配置。独立上传明确标识。
- React 与 Markdown 的“关键结果”以要点、引文、PDF 页序表呈现，明确待核对；未从文字推断数值、单位、组别或统计显著性。统计审查仍只有模型分类结果与材料不足提示，不是自动统计复核。
- `.venv/bin/python -B -m unittest -v test_app test_api test_quote_layouts`：44项中39通过、5浏览器跳过；React 构建通过。首次新增总结测试样例自身超过50字符，修正后通过。真实模型、剪贴板、表格及原文跳转的浏览器验证仍未完成；未实现结构化数值表或统计审查，T08 未完成。工作区未提交。

## T08：结构化字段与统计审查候选（未提交）

- 模型可建议组别、指标、数值、单位、区间及 P 值；仅原文引文中逐字匹配且满足字母/数字边界的字段保留，其余标待核对。即便逐字匹配，字段关系和统计含义仍需人工核对，不能判断显著性或证明数值与组别对应。
- React 和 Markdown 关键结果表增加上述字段，统计审查列出原文区间和 P 值；缺失字段不猜测。字段保留来源引文与 PDF 页序，旧报告缺字段时回退待核对。
- 定向3/3及 `npm run build` 通过；全套 `.venv/bin/python -B -m unittest -v test_app test_api test_quote_layouts` 46项中41通过、5浏览器跳过。合成/模拟数据，含 2 与20、g与mg、错误P值，真实模型、浏览器表格/剪贴板、科学语义和统计复核未验收。T08未完成；PDF.js与所有本轮改动仍未提交，注意工作区风险。

## T08：数值表达式与字段关系边界（工作区未提交）

- 旧路径和分段路径共用数值表达式检查，区分正负号（含 Unicode 负号）、千分位、小数及不等号；区分句末标点与小数点。字段字面匹配避免截取数字/单位中间部分，例如 1,200 不接受 200、毫克不接受克、mg 不接受 g；句末 mg. 与 P=0.04. 的完整字段可保留。无法匹配标待核对。
- 结果表将字段标为相互独立的原文摘录，明确不建立组别与数值对应关系；同句多组即使各字段均匹配也不能据此认定组合正确。所有字段及结论仍待人工核对，不产生统计显著性结论。
- 模拟 urllib、合成 PDF 覆盖旧路径/分段路径到 Markdown；定向边界与来源回归通过。`.venv/bin/python -B -m unittest -v test_app test_api test_quote_layouts`：48项中43通过、5浏览器跳过；React 构建通过。非完整数学表达式解析器，特殊计数法、希腊字母和复杂单位仍需人工核对；真实模型/浏览器未验收。全部变更未提交。

## T08：比较符、百分比与多组关系阻断补修（未提交）

- 数值匹配完整区分 <=、>=、≤、≥、<、> 和等号，避免把 p<=0.05 当作 p=0.05；值为 20% 时不接受裸 20（含百分号前空格），保留完整 20% 或标待核对。
- 对包含多个 Group/组或模型提出组别且原文存在多个数值的证据，保守转为信息卡，页面/Markdown 仅显示“多组数据对应关系无法确认，请核对原文”及原句，不展示可能错配的 claim 和字段组合。旧历史读取时同样应用显示保护，不修改存储的旧报告；这不是通用关系抽取，未覆盖所有组别写法。
- 正反例定向覆盖旧/分段路径、Markdown、<=/>=/≤/≥、百分号、错配的 Group A/30、旧历史；前端构建通过。新增 React 浏览器测试但因既有审批额度限制未运行。非浏览器全套 52 项中46通过、6浏览器跳过；后续两条针对错配 claim 的定向回归通过。未提交，真实模型与浏览器展示仍待 Lead 验收。
- 后续加严：即使原文未用 Group A/B 命名，只要存在多个数值且模型结论包含数值或提出组别，也回退显示原文及“组别或数值对应关系无法确认”，避免将不同指标的数字误对应。该策略可能保守隐藏合法结论；仅为启发式保护。两条读取路径/Markdown 定向3/3及 React 构建通过，浏览器仍未执行。
- 补修数字与半/全角百分号间有空白：数值表达式比较时规范化空白及百分号，原始引文不变；模拟模型在旧/分段两条路径均拒绝“响应率为20”，接受“响应率为20%/20％”。科学计数法尚无完整解析，对涉及科学计数法的数字结论和相关字段保守拒绝/待核对，防止截取系数误判。定向3/3；非浏览器全套53项47通过、6浏览器跳过；未提交。

## T11：显式路径 LangGraph 候选（未提交）

- 新增 workflow_router.py，校验 A、B、C、AB、BC、ABC 的明确顺序，拒绝跨序/模糊路径和旧列表选文；/workflow/plan 检查已保存全文、附件及选文来源。缺少可信预存案例集时 C 阻塞，保留“预存案例，未执行实时预测”标识，不编造案例、候选或评分。
- 新增 workflow_agent.py 的受约束 LangGraph 执行候选：A 调 PubMed 并保存列表，B 基于本地历史全文精读；A→B 要求本次检索包含同一 PMID，并把输出绑定新列表。材料缺失时可先完成可执行前缀并保留结果，后续阶段不执行。开启外部 LangChain/LangSmith 追踪时拒绝运行。当前无真实 C 工具/案例集，仍不能声称完成 ABC。
- FastAPI 实验端点 /workflow/execute 接受明确路径与 UUID；数据库记录请求指纹/结果，同 ID 同输入返回历史结果、不同输入或运行中返回409，避免盲目重复调用。进程中断留 running 视为结果未知，尚无自动恢复/重试或工作流事件流；不接前端，不具备自然语言模型路由。单独 /workflow/plan 不执行工具。
- `.venv/bin/python -B -m unittest -v test_app test_api test_quote_layouts test_workflow_router test_workflow_agent`：67项中61通过、6浏览器跳过；含模拟工具路径、跨序、缺材料、追踪阻断、A→B 来源重绑、C阻塞保留AB和同UUID并发幂等。无真实 PubMed/模型/Agent 端到端或浏览器验收。pip 初次下载因 TLS EOF 多次重试后手动取消，第二次 --retries 0 成功；当前 Python 3.9 LibreSSL 与 urllib3 提示兼容警告、LangGraph 提示将来的弃用，跨平台安装未核验。
- 本段和 PDF.js、T08 等所有工作区改动均未提交；远端最后核对 5d538a3。此前自动审批额度不足仍阻塞 Chromium 与 Git 写入提权，未绕过；需恢复后分组验证、提交、推送并核对。

## T11：来源绑定阻断与自然语言路径提议（未提交）

- 规划和执行统一校验历史全文来源：显式 PMID 与已绑定论文冲突/无法核实、给出当前列表却没有关联选文，均先澄清；独立全文且无选文约束仍允许。AB/ABC 缺 PMID 时规划明确 B 需选文，执行可先完成 A 后暂停。错误 PMID 在 B、BC、AB、ABC 下均不得调用检索/精读；完整独立工具与模拟来源回归覆盖。
- 新增 /workflow/interpret：仅把用户问题发送到配置的模型，请求 A/B/C 路径提议；不发送全文、不执行工具；后端严格限制允许路径，模糊或跨序澄清。执行仍需经来源和材料校验。模型注入或错误分类仍可能导致不符合用户意图的合法路径提议；尚无多轮自然语言会话、确认界面、真实模型或浏览器验收，不能称 T11 完成。
- 定向12/12通过（修正测试上下文遗漏 PMID 后），含错误PMID与缺失关联下零精读/模型调用、AB缺选文、独立全文正例、模型提议不可越权及仅发送问题；完整 `.venv/bin/python -B -m unittest -v test_app test_api test_quote_layouts test_workflow_router test_workflow_agent` 70项中64通过、6浏览器跳过。真实 PubMed/模型的该新版 Agent 全链路未运行，urllib3/LibreSSL 与 LangGraph 弃用警告仍在。
- 更新后全部工作区变更未提交；现有 Git/浏览器审批额度问题尚未解决，远端上次核对 5d538a3。

## T09/T11：会话上下文与自然语言提议增量（未提交）

- 实验性会话接口将当前主题、列表版本、PMID 和历史全文绑定保存在临时/本地库；换主题或切换列表清除旧选文和全文，切换选文清除旧全文，绑定全文时复用来源校验。明确选择独立全文会清除原检索上下文；缺失附件/不匹配不得绑定。
- 会话执行使用服务端上下文快照及递增版本；两阶段间检测版本变化并停后续工具，执行完成后若会话已切换（包括切走再切回）返回 stale_context，不把旧结果附到当前会话；已开始的工具/模型请求不保证取消，结果可能留在历史中。请求编号仍防重复。
- 自然语言模型可建议用户问题中的逐字检索主题，不接受模型编造的主题，也不自动更改会话或执行；路径提议明确标注仅校验路径/声明材料、来源仍需验证。用户可显式保存确认后的新主题。仅问题发给模型，不发送 PDF 或其他上下文。
- 定向多轮来源、换题、会话切换与切回、阶段间停止、路径提议4/4通过。完整 `.venv/bin/python -B -m unittest -v test_app test_api test_quote_layouts test_workflow_router test_workflow_agent`：74项中68通过、6浏览器跳过；均为临时库/模拟工具。尚无前端会话接入、真实模型连贯多轮和浏览器验收，也无运行中取消；会话路由属候选，T09/T11 未完成。
- 先前乘方表达式补修覆盖 1.2e-5、1.2×10^-5、上标表达式，字段待核对、数字结论保守拒绝，模拟旧/分段路径通过。工作区所有增量仍未提交；远端上次确认 5d538a3。

## T09/T10/T13：会话迟到绑定、预存案例边界与本地 PDF 资源（未提交）

- 修复新主题无选文时隐式绑定旧全文：先选文，或明确 independent=true 并清主题；绑定请求必须携带当前 session revision，过期请求409。模型 interpret 等待期间若会话版本变化，返回 stale_context 且不回传旧提议。模拟双列表覆盖换题后迟到旧绑定、独立全文、新列表重新选文和模型迟到。
- 新增 case_repository.py：仅加载格式完整、带 HTTPS 来源、非合成且 ID 不冲突的本地案例集；分子/疾病或表型/PMID 三项精确对照，无匹配时不生成候选/评分，固定标记“预存案例，未执行实时预测”。合成案例仅在测试显式允许；LangGraph 内部注入式工具验证匹配/不匹配并保留 B 报告。生产 API 尚未接入任何案例集，真实来源未核实，C 继续阻塞；T10未完成。
- PDF.js 构建时复制本地 CMap、标准字体与许可证，并由候选 FastAPI 提供同源资源；TestClient 检查资源200及不存在资源404。实际浏览器离线请求、版式与高亮仍未验收。
- `.venv/bin/python -B -m unittest -v test_app test_api test_quote_layouts test_workflow_router test_workflow_agent test_case_repository`：82项中76通过、6浏览器跳过；React构建通过。临时库、合成案例/模拟模型，真实案例、自然语言多轮 UI、实际离线及运行中取消均未验收。全部工作区未提交，审批限制未绕过。

## T14：取消与失败批次重试规划（工作区未提交）

- 新增取消终态及两套服务 `/executions/{id}/cancel`，SSE 支持 cancelled；React/旧页面有取消入口。取消后不保存迟到模型输出或报告，批次 in_progress 改 cancelled 并清除迟到结果；报告与 completed 事件在同一 SQLite 事务提交。若取消发生在 PDF 临时写入和报告提交之间，删除本次新建文件。取消已完成任务返回 completed，不覆盖终态。已发出的云模型请求可能继续运行、仍可能计费，界面和事件明确提示。
- 失败批次重试目前仅有本地规划：以页/块/偏移及段内容 SHA-256 验证重新提取文本完全一致，只返回 call_failed/invalid_output 批次；not_processed 单独列出，不重试 success/no_evidence；运行中、结果未知、已取消或文本不一致时拒绝。**尚无重试执行端点、持久化 attempt 或 UI，不会发起真实重试。**
- 临时库/模拟模型六项取消定向通过（解析中、模型中、批次迟到、提交前临时文件、已完成后取消、FastAPI SSE 终态）；重试规划定向4/4通过。React 构建及旧页 JS 语法通过；取消按钮浏览器测试已编写但未运行。
- 会话 query/list/select/document 写入均需 expected_revision，事务内核对，过期409；正常历史恢复使用当前版本。定向3/3，Lead 已独立并发复验通过。
- `.venv/bin/python -B -m unittest -v test_app test_api test_quote_layouts test_workflow_router test_workflow_agent test_case_repository`：91项中84通过、7浏览器跳过。未验证真实模型取消、跨进程故障、前端按钮及离线；尚未实现只重试失败步骤的执行与幂等 attempt，T14未完成。全部工作区未提交，先前审批额度限制未绕过。

## T09/T12/T13：工作流面板与事件回放候选（工作区未提交）

- 报告组装先于PDF文件创建，写入至事务完成均纳入清理；仅删除本次排他创建且确认未入库的文件，数据库提交状态未知时保留待恢复。Lead 已独立覆盖报告渲染异常、写入失败、并发取消、文件名冲突、事务回滚五类场景。
- 工作流 A/B/C 阶段事件按序持久化，含状态和耗时；`/workflow/executions/{id}/events` SSE 支持续传，终态与请求结果同事务。本机回环 HTTP + 模拟慢工具验证工具未结束先收到 running、完成终态及 Last-Event-ID 续传；事件只含阶段/状态/耗时，不含问题、参数、内部推理或论文原文。
- React 候选新增会话面板及 React Flow 节点：可设置主题、选择历史列表/论文/全文、请求模型提议、检查及显式执行路径；节点仅按实际事件更新并提供基础工具说明，历史可按会话查看事件并逐步前后回放、显示时间/回放标记，返回现场不覆盖现场状态。无可信案例来源时 C 仍阻塞。问题文本会发给配置模型，提议不自动执行；执行期间禁用会话切换。
- 会话 interpret/plan/execute 也必须携带 expected_revision，防止延迟旧请求按新上下文运行；缺版本400、过期409，测试确保不调用检索或模型。会话历史记录请求 ID/版本/时间，旧版本不得重复执行。已运行的外部请求不保证取消。
- `npm run build` 通过（React Flow use-client 和大包警告）；完整 `.venv/bin/python -B -m unittest -v test_app test_api test_quote_layouts test_workflow_router test_workflow_agent test_case_repository` 95项中87通过、8浏览器跳过。新增工作流面板/取消浏览器测试未运行，不能宣称页面可用或离线通过；工作流刷新恢复进行中请求、节点细节、暂停、真实案例、真实模型及完整 M1–M4 均未验收。全部工作区未提交。

## 换题 P0：检索主题显式确认（未提交）

- interpret 可在旧主题存在时返回用户问题中逐字摘录的新主题；涉及 A 的会话提议必须显式确认建议主题或明确沿用当前主题，确认前 plan/execute 均409。明显换题而模型未提出新主题时不能沿用旧主题，用户需手动设置。确认新主题在同一事务更新版本并清除旧选文/全文；确认沿用保留当前上下文。模型解析完成递增版本，迟到/并发旧提议不覆盖新会话。
- React 候选显示当前/建议/将执行检索词及全文/PMID，确认前禁用检查/执行；修改请求或主题输入清除旧提议。全文绑定改为用户显式勾选独立模式，不再自动清主题。浏览器测试已补但因审批额度限制未运行。
- 会话历史区分请求状态 completed 与业务结果 completed/needs_input/blocked/failed，保留路径、原因和回放时间；历史回放不改变现场事件状态。
- FastAPI+模拟 urllib/工具定向覆盖：模型漏提新主题不能执行旧词、手动设置新词、确认建议新词清旧绑定、明确沿用旧主题；历史 needs_input 与请求已结束分开。完整 `.venv/bin/python -B -m unittest -v test_app test_api test_quote_layouts test_workflow_router test_workflow_agent test_case_repository`：98项中90通过、8浏览器跳过。React构建通过；真实模型换题、UI输入/剪贴板、离线回放仍需浏览器验收。工作区未提交，历史开发分支远端最后核实 5d538a3。

## T10/T12：有来源预存案例与工作流输出候选（工作区未提交）

- 根据 PubMed PMID 15118073 公开摘要建立单条 EGFR / non-small-cell lung cancer 文献案例；研究观察特定 EGFR 突变与吉非替尼响应关联，不作为实时预测或个体治疗建议。案例文件由本地 manifest SHA-256 固定版本，修改后版本不匹配即不可用；会话绑定案例时冻结版本，变更后要求重新选择，不盲目重复 B。分子、疾病/表型、PMID 必须三项精确匹配，无匹配保留 B 报告，不生成候选/评分。
- API提供案例清单和会话条件；React候选工作流可选择案例、展示匹配/无匹配、预存/非预测标识及来源链接，B 结果可显式打开报告，历史回放仅到终点展示当时冻结的结果。代码仅校验来源链接、哈希与匹配条件，不自动证明医学结论。源文献公开摘要核对，真实全文/病例临床适用性未验证，不能用于临床决策。
- 检索无结果保留安全提示“检索无结果，请调整检索词”，与服务失败区分。重试预览接口按原始 PDF SHA-256 和段落哈希双重验证，只预览失败批次，不调用模型；实际重试仍未实现。
- 模拟来源绑定及案例匹配/不匹配、版本变化停执行、源文件篡改阻断等定向通过；内置公开案例正反精确匹配通过。`npm run build` 通过；全套102项中94通过、8浏览器跳过。真实模型ABC/真实公开PDF、前端/离线回放与信息可读性未验收，T10/T12/T13未完成；所有修改未提交，远端上次确认5d538a3。

## MVP 第一小版：案例化合物与靶点分离

- 预存案例更新为 v2：吉非替尼（gefitinib，别名吉非替尼）与靶点 EGFR 分列，来源 PMID 15118073；显示适用条件、来源及非预测标识。单独 C 允许凭化合物和疾病匹配唯一案例，多项匹配须澄清；BC/ABC 必须校验全文和所选 PMID，错配保留 B。
- React 案例表单、会话快照及后端采用同一字段；旧工作流历史保存原始结果，不重新推导。定向 23 项通过，React 构建通过；完整回归及浏览器真实交互以本轮后续记录为准。

## MVP 第二小版：入口、面板刷新与原文定位

- 加入 Ant Design 基础提问控件与主题，页头提供 Agent 工作流入口；工作流执行后刷新检索与精读历史，普通检索或精读结束后刷新工作流可选列表。
- 点击查看原文后滚动至首个高亮，重复点击和同页切换也重新定位，保留缩放与回放；旧案例回放缺少 v2 字段时仍显示其原始描述。
- `npm --prefix frontend run build` 通过；`NB_BROWSER_TESTS=1 .venv/bin/python -B -m unittest discover -q` 104/104 通过，使用临时测试库，日志 `/private/tmp/nb-ant-browser.log`。工作流刷新和高亮滚动使用受控浏览器测试，真实服务端到端验收由 Lead 继续。
- `npm audit` 对既有 Vite 开发依赖报告 1 个 critical 和 esbuild 1 个 moderate；本版没有启动或对外暴露 Vite 开发服务器，生产页面由 FastAPI 提供构建产物。依赖升级和兼容验证尚未完成。

## MVP Lite P0 候选（codex/mvp-lite）

- 默认 `/` 提供问题、PDF、真实事件时间线和结果，`/workspace` 保留原工作台。复用现有解析、检索、精读 SSE 和预存案例 API；选文后就近上传，切换选文及新检索清除旧文件，选文期间禁止顶部独立分析，执行中锁定选文。
- 五区报告保留引用、覆盖与人工核对提示，原文用 Drawer 打开。示例分别运行 PubMed 英文检索、读取本机最近历史、调用固定来源的吉非替尼预存案例；空节统一提示。
- `npm --prefix frontend run build` 通过；`NB_BROWSER_TESTS=1 .venv/bin/python -B -m unittest discover -q` 使用临时库验证，最终结果见交付记录。视觉空态 1440/820/390 无页面级横向溢出。真实模型与真实历史验收由 Lead 执行。
- 范围限制：自由问题的 C 仍需明确案例参数，通过原工作台补充；ABC 在 B 完成后提示继续对照，不自动推断案例或声称已完成。未实现 Lite 刷新后恢复运行，原工作台保留既有恢复能力。

## Lite 自动获取开放全文

- 选中论文后通过 PMC ID Converter 和 PMC 开放数据元数据核对 PMID、版本及开放状态，从固定来源获取 PDF 并走既有绑定精读；无法确认、无 PDF 或网络失败时提示手动上传。下载限制 20 MB，拒绝重定向和非固定对象地址。
- 临时库完整 Chromium 回归 `NB_BROWSER_TESTS=1 .venv/bin/python -B -m unittest discover -q` 110/110；模拟覆盖自动精读、无全文回退和错源。真实 PMID 39377163 获取 PMC11985402.1 PDF 成功（3,370,328 字节），未调用真实模型验证自动整条链路。

## 吉非替尼示例：实时文献检索

- Lite 示例改为实时 PubMed 检索 gefitinib、EGFR 和非小细胞肺癌，并尝试自动获取第一篇结果的 PMC 开放 PDF 后走选文绑定精读；没有开放 PDF 时提示上传，不再将预存案例当作检索结果。旧工作台预存案例功能保持可用。
- 测试以模拟检索和模型、临时数据库验证自动精读及无法获取全文的回退；真实模型端到端和服务器更新由 Lead 验收。

## V1.1 D01：访客任务隔离基础

- 新增独立任务创建和读取接口，按 UUID 分目录，仅存随机凭证的哈希；跨任务、无凭证均拒绝，响应禁止缓存。相同请求编号仅在原凭证及输入一致时读取原任务，其他重试返回冲突；当前阶段只创建 `not_started` 任务，不触发外部调用。
- 临时目录测试双访客隔离、错误凭证、输入变更冲突、8 并发同编号唯一创建、24 小时过期不可访问及固定回放文件哈希不变。任务执行、前端刷新空白、文件清理和上传将在后续步骤完成；固定流程与回放暂沿用原入口。

## V1.1 D02：自由规划与任务界面基础

- 首页默认空白；点击预设填入固定问题，修改后走自由规划。规划器约束七种 A/B/C 组合、药名出处、PMID 和输入格式，不执行模型指定 URL 或路径；当前自由模式只返回规划，尚不调用 A/B/C。
- 创建与启动分离：创建响应丢失不会产生外调，同凭证启动幂等；PDF.js 使用任务请求头，访问时核验凭证和哈希。终态过期任务在新建时清理，运行/等待上传不清理；服务重启标记中断任务。固定回放继续使用独立文件。
- `NB_BROWSER_TESTS=1 .venv/bin/python -B -m unittest -v test_demo_api test_demo_planner test_demo_pipeline`：12/12 通过；模拟规划和固定任务，尚未验证真实自由路由模型。前端构建通过。

## V1.1 D03/D04：自由检索与独立预测候选

- 自由任务接入 PubMed 检索、PMID 去重、可核对 DOI/PMCID、候选排序和 PMC 开放 PDF 尝试；指定 PMID 只查指定文献。若无可用全文，保留候选并进入等待；B 精读及上传尚未接入，不宣称完整分析。
- C 独立使用 PubChem 确认单一 CID 与 SMILES，再仅以 SMILES 调用 ChEMBL；保存完整结果及人源子集，保留三列原始分类。结构歧义或服务失败保留其他步骤的结果。
- 临时目录 `NB_BROWSER_TESTS=1 .venv/bin/python -B -m unittest -q test_demo_api test_demo_planner test_demo_free test_demo_pipeline` 18/18 通过，覆盖首篇失败次篇成功、指定 PMID 不换文、B 无 PMID 待上传、来源不符及预测请求体。真实 PubChem/ChEMBL 咖啡因 CID 2519 返回 339 条、人源 255 条，脱敏原始记录 `/private/tmp/v11-caffeine-prediction.json`；真实规划器及完整访客浏览器链未验。

## V1.1 D05：PDF 上传与精读候选

- 自动获取全文后走身份核对和现有引文数字校验；无法自动获取时允许本任务选文上传。上传校验任务凭证、版本、PMID、题名及可得 DOI，拒绝损坏、加密、超限或身份不明；精读失败不生成报告。B 无选文时可独立上传，但明确标识未绑定检索论文。
- 续读不重调 C，保留已完成预测；PDF.js 按任务凭证读取且验证文件哈希。限制为前 100 块及单块截断，界面提示覆盖范围。
- 同步支持显式 PubChem CID，并区分无开放 PDF、暂时故障、身份待核对和未尝试。临时库 `NB_BROWSER_TESTS=1 .venv/bin/python -B -m unittest -q test_demo_api test_demo_planner test_demo_free test_demo_pipeline test_open_access` 24/24 通过，含上传、错文、旧版本、预测复用和浏览器受保护 PDF。真实 PMC11985402.1 + 云模型函数级运行：身份匹配、3 条引文、100/396 块、1 块截断；真实完整访客上传链尚未独立验收，D06 对照尚未接入。

## V1.1 D06：保守证据对照与回放候选

- 精读与预测均完成时，仅对已绑定论文的原始引文进行保守文本核对：药物名称、人源标识、精确 ChEMBL 靶点 ID 和直接实验词须可见；即使同现也标人工复核。区分未覆盖、物种不符、分类不确定和可能冲突，缺失标识不推断无证据；独立上传不宣称与检索论文对应。
- PDF 自动获取使用 60 秒总等待预算，按候选区分超时及未尝试，后台超时的下载不触发精读或后续执行。固定回放用独立临时目录实测关闭后端 urllib、阻断浏览器非本机请求，成功打开原文高亮，外部请求 0。
- 临时任务真实模型 ABC：问题含 caffeine 和指定 PMID 39377163，规划 A/B/C，检索、PubChem、ChEMBL、精读、对照均完成；PMC 全文已核验、3 条引文、预测 339 条，证据关联为 needs_review。日志 `/private/tmp/v11-real-abc.log`，未访问真实库。完整回归 133/133（新增独立上传测试前），新增定向测试 20/20 和独立上传/PMID 冲突单项通过；浏览器真实模型全链、任意实验实体的自动映射与用户资料仍需 Lead 独立验收。

## V1.1 发布候选验证补充

- 真实浏览器使用随机本机端口、临时目录、真实模型和公开论文运行 caffeine + PMID 39377163 的 ABC，完成检索、预测、精读与待核对对照，并打开受保护原文高亮 1 处；证据 `/private/tmp/v11-real-browser.log`、`/private/tmp/v11-real-browser.png`。与公网及 Lead 独立验收分开。
- 浏览器模拟任务已创建但响应丢失，确认无启动请求并可安全新建；任务令牌不持久化。完整 Chromium 套件 134/134（本次新增响应丢失断言前），随后相关定向回归通过。
- 自由对照必须在同一引文出现药物名称与精确 ChEMBL 编号，多数论文仅写靶点名称，不能普遍自动对齐；同现也不能证明直接实验。固定回放由 Lead 保管的已验收文件提供，未部署或覆盖公网。

## V1.1：固定来源与精读规划修复

- 固定案例显示准确题名、PubMed PMID 26191003 详情和 PMC4490227 全文外链，内部原文定位保留；任务标签依据已执行任务模式，不随输入框后续编辑改变。
- 模型规划提示明确检索加精读须选 AB；服务端对明确要求精读但被遗漏的结果补 B，遇到明确不精读却规划 B 时要求确认，避免误报搜索完成。
- 真实模型原句“关于铜绿假单胞菌的文献并进行精读”：规划 AB、检索 Pseudomonas aeruginosa，前 8 篇候选不可取、第 9 条开放全文取得、后续精读完成并返回 3 条要点；临时库日志 `/private/tmp/v11-real-reading.log`。结果仅作开发实测，待独立验收。
- 当前上传仅支持 PDF（包括可尝试 OCR 的扫描版 PDF）；PNG/JPEG 等独立图片不支持，签名校验会拒绝，不应宣传图片分析能力。
