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

## 操作

1. 检索文献并选择结果，下载或自行准备其对应的 PDF。PubMed 条目不代表可获取全文。
2. 上传 PDF 后，程序比较首页题名。未匹配时请自行核对后确认，确认状态会记录在报告中。也可选择独立精读。
3. 原件在本机解析。最多前 100 个文本块会发送给配置的云端模型，页面提示截断及无法读取的页码。只显示模型引文与提取文本逐字匹配的要点，点击引用查看 PDF 对应页及高亮。
4. 在离线回放中选择一次历史精读，使用上一步、下一步查看保存的步骤。回放从本地加载 PDF 和结果，不请求检索或模型服务。

## 当前限制

模型要点需要人工核对，引文匹配并不证明要点的科学结论正确。标题匹配失败后的用户确认仅代表人工确认，不是自动鉴定。复杂表格、混合扫描页、OCR 识别和旋转页面需要继续验证。没有联网时不能进行新检索或新精读。当前流程需要用户上传全文，尚未自动获取全文、流式显示模型进度或提供完整十部分报告。前端和后端仍是轻量原型，尚未迁移到 React、FastAPI 或 LangGraph。

运行测试：

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest -v test_app
```
