# 开发、测试与打包

## 取得完整源码

使用 Git 克隆 [项目](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory) 或使用完整源码压缩包。GitHub 的 Download ZIP 按 [.gitattributes](../.gitattributes) 导出安装内容，会省略测试、前端源码、评测与文档。开发和重建页面请使用完整仓库。所有模型评测均为自愿启用，普通测试不需要 API 密钥。

建议在独立的 AstrBot 4.30.5 检出目录中使用 Python 3.12 和 uv。下面的命令从空的开发目录开始，使用相对路径。避免在已有生产实例中重复克隆或同步依赖。

```sh
git clone --branch v4.30.5 --depth 1 https://github.com/AstrBotDevs/AstrBot.git
cd AstrBot
uv sync --no-dev --no-install-project
git clone https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory.git data/plugins/astrbot_plugin_yunjian_memory
uv pip install -r data/plugins/astrbot_plugin_yunjian_memory/requirements.txt "pytest>=8.4" "pytest-asyncio>=1.1" ruff==0.15.22 playwright psutil
uv run --no-sync python -m playwright install chromium
cd data/plugins/astrbot_plugin_yunjian_memory
```

以下命令均在插件根目录运行。`uv run --no-sync` 使用上级宿主环境并保留开发依赖。已激活同一个环境时也可以直接运行其中的 Python。独立核心测试可直接建立虚拟环境，仅需运行依赖、pytest 与 pytest-asyncio。宿主集成与在线评测需要 AstrBot。

## 检查与迭代

```sh
uv run --no-sync ruff format .
uv run --no-sync ruff check .
uv run --no-sync python -m pytest -q
uv run --no-sync python benchmarks/evaluate.py --errors
uv run --no-sync python benchmarks/evaluate.py --holdout --errors
```

静态分析须指向宿主解释器。在 PowerShell 中使用 `$python = uv run --no-sync python -c "import sys; print(sys.executable)"`，在 Bash 中使用 `python=$(uv run --no-sync python -c 'import sys; print(sys.executable)')`，然后执行 `uvx pyright -p pyrightconfig.json --pythonpath "$python"`。检查范围是入口和运行时代码。

前端使用 Node.js 24 与 pnpm 12.16.1。`build` 执行 Vue 类型检查并重新生成 [views/dashboard](../views/dashboard/index.html)，包含静态资源和第三方声明。浏览器用例运行生产构建。宿主源码可用时使用它的 Bridge 脚本，单独检出插件时用测试替身。Linux 缺少浏览器系统依赖时可参照 [CI](../.github/workflows/ci.yml) 的 Chromium 安装步骤。

```sh
cd frontend
pnpm install --frozen-lockfile
pnpm run build
pnpm exec playwright install chromium
pnpm test
cd ..
uv run --no-sync python tests/integration/host_runner.py --browser
```

- [核心测试](../tests) 覆盖时间版本、权限、过滤、并发、持久化、恢复、提供商故障、同维切换、缓存撤销、遗忘与召回预算等风险。不要给离线测试配置真实凭据。
- [宿主验收](../tests/integration/host_runner.py) 在独立进程的临时 `ASTRBOT_ROOT` 下使用真实插件管理器、消息对象、路由、回调、重载和卸载。传入 `--browser` 时用 Chromium 桥接到隔离后端。[SDK 检查](../tests/integration/native_providers.py) 使用本机模拟传输，不会联络外部模型。
- [页面测试](../frontend/tests) 验证两种主题、1920、1440、1280、768 和 390 像素宽度、可访问性、长文本、故障与慢响应、危险操作和变更反馈。页面导航或标签变化时同步 [中文](zh/webui.md) 和 [英文](en/webui.md) 指南。管理接口变化同步 [API](API.md) 和 TypeScript 类型。
- [中文集与真实模型](BENCHMARKS.md)、[规模测试](BENCHMARK_SCALE.md) 说明样本、调用成本与复现命令。诊断避免输出密钥、真实身份、原文、向量或含认证信息的 URL。

## 打包

[脚本](../scripts/package.py) 从当前插件仓库的 **Git 索引** 读取已暂存内容或干净检出的内容。先检查 `git status` 与 `git diff --cached`。未暂存修改不会进入归档。从完整源码包重建时在干净的解压目录执行 `git init`，核对后 `git add .`，无需提交。不要在安装子集上尝试重建开发包。

```sh
uv run --no-sync python scripts/package.py --source
uv run --no-sync python tests/integration/host_runner.py --browser --archive dist/astrbot_plugin_yunjian_memory-1.3.0.zip
```

默认 `dist` 中有运行 ZIP 和 `SHA256SUMS.txt`，传入 `--source` 另生成完整源码包。安装包只含单层插件目录、入口、元数据、配置、依赖、说明与许可、图标、运行模块及编译后的视图。压缩和展开体积各不得超过 16,000,000 字节。脚本拒绝越界路径、符号链接、可疑凭据、缺失资源和不匹配版本。人工复查仍然必要。

用 `git archive --format=zip --prefix=astrbot_plugin_yunjian_memory-main/ -o export.zip HEAD` 对已提交版本生成模拟仓库下载包。执行 `uv run --no-sync python scripts/package.py --source --check-export export.zip` 比较所有文件内容。外层目录、时间与 ZIP 算法可能使压缩包摘要不同。

## 自动验证

[GitHub Actions](../.github/workflows/ci.yml) 分开运行独立核心和宿主验收。核心矩阵包含 Windows、Linux 和 Linux ARM64，宿主包含最低版本 v4.30.0 和 v4.30.5，另解析最新正式版。CI 不发布 Release、不调用付费服务、不提交插件市场。CI 计划覆盖的环境与实际通过的任务应分别核实，以对应提交的运行记录为准。

在 Windows 执行 AstrBot 自身测试时，`test_disabled_version_and_escaping_resources_rejected` 创建符号链接可能触发 WinError 1314。开发环境中选取的 206 项上游相关测试，Windows 通过 205 项，另 1 项受此权限限制，Linux 容器通过 206 项。此处没有改动宿主测试或系统权限。
