# NB 科研助手

当前是 M1 开发版。支持真实 PubMed 检索、选择论文、上传 PDF、本地文本提取与扫描页 OCR、调用兼容 OpenAI Chat Completions 的云端模型、引用定位和本地步骤回放。

## 启动

需要 Python 3.9 或更新版本、PyMuPDF，以及扫描页所需的 Tesseract 和中英文语言包。

```sh
python3 -m pip install -r requirements.txt
cp -n .env.example .env
chmod 600 .env
# 在 .env 中填入同一服务商的 NB_API_KEY、NB_MODEL 和 NB_API_BASE 后启动
python3 app.py
```

启动时读取项目根目录的 `.env`，同名环境变量优先。每行填写一个 KEY=value，基础地址不含 /chat/completions，修改后重启。使用浏览器打开 http://127.0.0.1:8765。模型密钥只由本机服务读取，勿提交密钥。PDF 和生成结果保存在项目目录的 `data/` 和 `nb.sqlite3`，这些文件已由 `.gitignore` 排除。

健康检查：`curl http://127.0.0.1:8765/health`；在启动服务的终端按 Ctrl-C 停止。不配置密钥也可以打开历史记录和本地回放；新精读需要密钥。

## 数据备份与迁移

停止服务后，在仓库目录使用 SQLite 备份数据库，并单独备份整个 `data/` 目录以保留 PDF：

```sh
sqlite3 nb.sqlite3 '.backup nb-backup.sqlite3'
```

把备份放在仓库外的安全位置，勿提交。启动时应用对旧数据库增量建表并设置数据库版本 1，保留已有记录；再次启动可重复执行。迁移前应先在备份副本上验证。遇到更高版本的数据库，应用拒绝打开，避免以旧版本修改它。恢复时停止服务，先另存现有数据库和 `data/`，再恢复匹配的一组备份。

### FastAPI 迁移候选入口

安装依赖后可用 `python3 api.py` 在 `127.0.0.1:8766` 启动 FastAPI 候选服务。构建 React 页面后候选入口会提供该页面；未构建时回退到原页面。它与原服务不能同时使用同一数据库；请先停止原服务。候选链路已通过临时数据和模拟模型的浏览器测试，真实模型和离线冷启动尚待独立验收，因此原入口仍为 `python3 app.py`。

构建页面（需要 Node.js 和 npm）：

```sh
cd frontend
npm ci
npm run build
cd ..
```

## 操作

1. 检索文献并选择结果，下载或自行准备其对应的 PDF。PubMed 条目不代表可获取全文。
2. 上传 PDF 后，程序比较首页题名。未匹配时请自行核对后确认，确认状态会记录在报告中。也可选择独立精读。
3. 原件在本机解析。最多前 100 个文本块会发送给配置的云端模型，页面提示截断及无法读取的页码。只显示模型引文与提取文本逐字匹配的要点，点击引用查看 PDF 对应页及高亮。
4. 在离线回放中选择一次历史精读，使用上一步、下一步查看保存的步骤。回放从本地加载 PDF 和结果，不请求检索或模型服务。

## 当前限制

模型要点需要人工核对，引文匹配并不证明要点的科学结论正确。标题匹配失败后的用户确认仅代表人工确认，不是自动鉴定。复杂表格、混合扫描页、OCR 识别和旋转页面需要继续验证。没有联网时不能进行新检索或新精读。当前流程需要用户上传全文，支持实时阶段事件，但不流式显示模型正文；尚未自动获取全文或提供完整十部分报告。React、TypeScript、Vite 和 FastAPI 为候选迁移链路，LangGraph 工作流面板为实验功能，真实浏览器和完整多轮流程尚未验收。自然语言提议会把用户问题发送给配置的模型，但不会发送全文，也不会自动执行；执行仍须后端检查材料和来源。

预存案例集目前包含一条 [吉非替尼、EGFR 与非小细胞肺癌的公开文献案例（PMID 15118073）](https://pubmed.ncbi.nlm.nih.gov/15118073/)。化合物（gefitinib 或吉非替尼）与靶点 EGFR 分开填写；单独对照以化合物和疾病匹配唯一案例，组合精读必须匹配所选文献 PMID。案例集以清单中的哈希固定版本。它是文献对照，**不是实时预测或个体治疗建议**；没有匹配时不会生成候选或评分。

实验性分段分析默认关闭。仅在了解额外模型调用和费用后，可在启动服务的环境中设置 `NB_BATCH_LIMIT` 为 1–10；该值限制单次执行最多发出的批次数。报告记录各批状态及对应页、文本块和字符范围；未处理、失败或无效输出不算成功覆盖。即使全部提取文本都已处理，也不能据此认定 PDF 内容完整提取或模型结论正确。中断后的进行中批次结果未知，不自动重试。此路径尚未进行真实模型及浏览器验收。

安装开发依赖并运行完整测试（含 Chromium，需先按上面步骤构建页面）：

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m playwright install chromium
NB_BROWSER_TESTS=1 .venv/bin/python -B -m unittest -v test_app test_api test_quote_layouts test_workflow_router test_workflow_agent test_case_repository
```

不设置 `NB_BROWSER_TESTS=1` 时浏览器测试会明确标记为跳过，不能当作浏览器验收通过。扫描测试还需要安装 Tesseract 和 `eng`、`chi_sim` 数据。
