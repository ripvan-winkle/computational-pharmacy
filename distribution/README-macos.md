# 科研 Agent macOS 本地运行包

## 适用环境

- 此包在 Apple Silicon（arm64）macOS 上构建，仅在构建机器的 macOS 27.3 环境测试；Intel Mac 和其他 macOS 版本尚未验证。
- 后端为 PyInstaller 打包产物，前端为静态构建文件。打包或混淆只能降低直接查看源码的便利性，**不等于源码保密**。
- 包未进行 Apple 开发者签名或公证，在其他电脑上可能被系统拦截；请按该电脑的安全策略处理。
- 新任务需要网络、兼容 OpenAI Chat Completions 的模型服务和有效 API Key。固定案例第一次运行需要联网获取公开文献和相关服务数据。
- 为避免未经核实再分发论文，本包不含 PDF、已录制历史或固定回放；“历史回放”在未另行准备并核验记录时不可用。

## 启动

1. 在 Finder 中打开本目录，运行“启动科研Agent.command”。
2. 在终端中输入自己的模型 API Key（输入不回显），以及模型 API Base 和模型名称。使用默认 OpenAI 值时，在对应提示直接回车。选择非 OpenAI 服务时，需填写该服务商实际兼容的地址及模型名。
3. 打开终端提示的本机地址，默认 `http://127.0.0.1:8765/demo/`。程序只监听本机回环地址；结束时在终端按 `Ctrl-C`。

密钥仅放在运行进程的环境中，不写入此包；请自行管理凭据。也可预先在终端设置 `NB_API_KEY`、`NB_API_BASE`、`NB_MODEL` 后运行启动脚本。请勿把密钥、隐私资料或已有用户数据库放入交付目录。问题和论文提取文字会发送给所配置的模型服务。

运行时数据默认写入当前用户的 `~/Library/Application Support/ResearchAgentDemo/data`，不使用原项目的数据库。可在启动前设置 `DEMO_DATA_DIR` 指向另一个独立目录、设置 `NB_DEMO_PORT` 更换端口。不要将用户数据目录随作业包分发。

## 扫描 PDF 的 OCR

文本型 PDF 可直接分析。扫描 PDF 需要另行安装 Tesseract 和 `eng`、`chi_sim` 语言数据；本包不含 Homebrew 程序或语言包。Apple Silicon 的 Homebrew 用户可自行安装 `tesseract` 和包含简体中文数据的 `tesseract-lang`，并检查 `tesseract --list-langs`。如语言数据不在 `/opt/homebrew/share/tessdata`，请设置 `TESSDATA_PREFIX` 为包含两个 `.traineddata` 文件的目录。缺少组件时 OCR 会提示失败，其他流程仍可启动。当前首页不显示单独的图片上传入口。

## 许可证及边界

`第三方许可/依赖许可证清单.md` 和其子目录包含构建依赖的许可证元数据和可找到的许可文件；清单可能包含未进入最终程序的构建依赖，也可能存在需进一步核实的条目。PDF.js 的许可文本也随静态资源提供。

其中 PyMuPDF 1.26.5 采用 **GNU AGPL-3.0 或 Artifex 商业授权**。打包不会改变第三方许可；提交或再分发前，应核实所采用授权及相应源码提供义务。参见 [PyMuPDF 官方许可说明](https://pymupdf.io/licensing)。不要将本运行包视为免除这些义务的方式。

生成内容与预测仅供科研参考，需核对原文、覆盖范围和研究条件，不构成医疗建议。更详细的用户操作见“科研Agent-使用说明与介绍.md”。
