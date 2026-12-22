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
