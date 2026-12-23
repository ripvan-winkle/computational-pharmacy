# 访客演示图片 OCR 运行要求

访客任务接受最多 5 张 PNG/JPEG，每张不超过 8 MiB、总计不超过 20 MiB，每张不超过 2000 万像素。图片在各自任务目录保存，仅凭任务令牌访问。识别出的文字和用户问题会发送到已配置的模型；结果明确标为截图，不等于全文或已核验的论文身份。引用目前只定位到图片序号和 OCR 文本，不提供图片内的高亮坐标。每张 OCR 文本最多送入 12000 字符，超出会标明截断。模型结论及 OCR 都必须人工核对。

图片附带问题时，识别后由规划器判断额外请求；明确要求的文献检索或靶点预测使用现有 A/C 工具，结果与截图并列展示，不能据此断言两者来源或结论一致。需要论文全文精读时标记部分完成并提示另行提供 PDF；截图本身不能代替完整论文。识别失败时不会启动规划或科研工具。

运行环境需要 Tesseract 及 `eng`、`chi_sim` 两个语言包。Debian/Ubuntu 的镜像构建阶段可加入：

```dockerfile
RUN apt-get update && apt-get install -y --no-install-recommends \
    tesseract-ocr tesseract-ocr-eng tesseract-ocr-chi-sim \
    && rm -rf /var/lib/apt/lists/*
```

与原访客镜像一样安装 `requirements.txt` 并构建 `frontend`，仅复制审查过的应用源码及前端构建产物；不要将 `.env`、用户数据、论文、数据库或任务目录复制进镜像。模型配置在运行时以受控环境变量注入，`DEMO_DATA_DIR` 使用独立的访客数据目录。若语言包位置非 Tesseract 默认目录，设置 `TESSDATA_PREFIX` 为含 `eng.traineddata` 和 `chi_sim.traineddata` 的目录。

镜像内用 `tesseract --list-langs` 确认两个语言包，再用真实图片和临时访客数据目录验证完整链路。缺少 Tesseract、语言包或图片无法识别时，任务明确显示 OCR 失败，不调用分析模型；其他 PDF 流程保持原样。Linux 容器安装与真实部署需在目标镜像独立验证，不能由 macOS 本机结果推断。
