# macOS 作业运行包：构建与验收记录

## 交付物

- 运行目录：`deliveries/科研Agent-macOS-arm64-20261224-142636/`
- ZIP：`deliveries/科研Agent-macOS-arm64-20261224-142636.zip`
- ZIP 大小：32,449,711 字节，约 31 MiB。
- ZIP SHA-256：`8ba6b2044b2cc0ffa57569011451d4d82654c858453d44965e25c9bf5d5c7c93`
- 应用源码基线：`20aade4`；构建脚本和说明单独跟踪在 `distribution/`。

运行目录和 ZIP 均为本地构建物，已通过 `.gitignore` 排除，不推送远端。目录内提供“运行说明”“科研 Agent 使用说明”、第三方许可目录和逐文件 SHA-256 清单。后端使用 PyInstaller 6.16.0，前端使用项目锁文件在临时目录独立安装并构建。打包不等于源码保密，也不改变依赖许可证。

## 构建

在 macOS arm64 上，从项目根目录执行：

```bash
bash distribution/build_macos.sh
```

脚本在 `/private/tmp` 新建隔离构建目录，只复制列出的运行模块及 Git 跟踪的前端文件，创建临时 Python 环境并安装锁定依赖，用 `npm ci` 构建前端。它在 `deliveries/` 下新建带时间戳的目录和 ZIP，生成许可证清单及文件哈希，并拒绝文件名检查命中的私有材料或指向包外的符号链接。Python 3、Node/npm、Git 与网络需预先可用。运行时 API 配置不写入构建物。

此流程固定了项目 Python 依赖、PyInstaller 版本及 npm 锁文件，但不承诺不同构建之间产生逐字节一致的 ZIP。脚本不安装或打包 Tesseract；OCR 由运行电脑自行提供。

## 本机实测

实测主机为 macOS 27.3、Apple Silicon arm64。运行包仅监听 `127.0.0.1`；通过测试脚本设置独立临时数据目录，并在不继承项目 Python 环境和真实模型凭据的子进程中启动。

1. 完整重跑 `bash distribution/build_macos.sh`，成功生成目录、ZIP 和 SHA-256。
2. 使用 `ditto -x -k` 将最终 ZIP 解压到新的临时目录；启动脚本与后端的执行权限保留。
3. `.venv/bin/python -B distribution/test_macos_bundle.py <解压后目录> --launcher --browser --live-fixed`：通过启动脚本、静态页面、合成 PDF 精读、问题传递、独立来源、访客隔离、宿主 OCR、Chromium 原文高亮；从空数据目录首次联网下载固定案例 PDF 并通过版本和哈希校验。
4. 同一测试加 `--launcher --missing-ocr`：缺失语言数据时明确提示 OCR 失败，未调用模型。
5. 核对 ZIP 689 个条目：未发现 `.env`、数据库、论文 PDF、项目 Python 源码、私钥文件、`.git`、`node_modules` 或缓存目录；包内无指向外部的符号链接。逐文件清单 470 项哈希均匹配。与本机配置的 API Key 进行不输出内容的字节比较，未发现匹配。

模型部分使用本地模拟服务；未在最终运行包内调用真实云模型。固定案例只验证了首次联网取文和校验，未在本次打包验收中完成全部实时预测与模型步骤。Intel Mac、其他 macOS 版本、其他电脑的签名/公证行为以及无 Homebrew 环境下的 OCR 安装未验证。

日志位于本机临时目录：`/private/tmp/nb-macos-rebuild-final.log`、`/private/tmp/nb-submission-final-smoke.log` 和 `/private/tmp/nb-submission-final-no-ocr.log`。包内没有预置论文或验收回放；固定案例第一次运行需要联网，离线回放在管理员单独准备合规记录前不可用。

## 许可证核查范围

运行包内附有 PyMuPDF 1.26.5 的 AGPL 文本，且其元数据显示同时存在 Artifex 商业授权；提交或分发时应核实实际授权以及相应源码提供义务。PDF.js 的 Apache-2.0 文本及构建环境可找到的其他许可证已收集。

自动清单覆盖的构建依赖多于实际运行产物；`langchain-core`、`langsmith`、`@esbuild/darwin-arm64`、`canvas` 在当前隔离安装中未发现独立许可文件，列出的许可证类型来自包元数据，实际分发范围和许可文本仍需核实。`toggle-selection` 补充了上游当前许可文本，但其原版本提交未包含该文件，适用性仍需核实。该记录不是完整的法律意见或第三方许可证审计。
