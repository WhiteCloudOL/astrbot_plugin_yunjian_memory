# 开发、测试与打包

## 准备独立环境

开发请克隆[完整仓库](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory)或下载源码包。GitHub 的 Download ZIP 按 [.gitattributes](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/.gitattributes) 导出安装文件。安装包包含插件运行文件、已构建的控制台、使用文档和页面截图。前端源码、测试、评测数据与开发脚本需从完整仓库取得。

在空目录中用 Python 3.12、uv 和 AstrBot 4.30.5 搭建开发环境，避免影响生产实例。

```sh
git clone --branch v4.30.5 --depth 1 https://github.com/AstrBotDevs/AstrBot.git
cd AstrBot
uv sync --no-dev --no-install-project
git clone https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory.git data/plugins/astrbot_plugin_yunjian_memory
uv pip install -r data/plugins/astrbot_plugin_yunjian_memory/requirements.txt "pytest>=8.4" "pytest-asyncio>=1.1" ruff==0.15.22 playwright psutil
uv run --no-sync python -m playwright install chromium
cd data/plugins/astrbot_plugin_yunjian_memory
```

## 检查与迭代

### 后端

以下命令从插件根目录运行。`--no-sync` 保留宿主环境中的开发依赖。仅做[核心测试](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/tree/main/tests)时也可用独立虚拟环境，安装运行依赖、pytest 和 pytest-asyncio。

```sh
uv run --no-sync ruff format .
uv run --no-sync ruff check .
uv run --no-sync python -m pytest -q
uv run --no-sync python benchmarks/evaluate.py --errors
uv run --no-sync python benchmarks/evaluate.py --holdout --errors
```

静态检查要使用宿主解释器。按当前终端取得路径，再执行最后一行。

```sh
# PowerShell
$python = uv run --no-sync python -c "import sys; print(sys.executable)"
# Bash
python=$(uv run --no-sync python -c 'import sys; print(sys.executable)')

uvx pyright -p pyrightconfig.json --pythonpath "$python"
```

### 前端与宿主

推荐 Node.js 24 和 pnpm 12.16.1。`build` 先检查类型，再生成[管理页与许可声明](../views/dashboard/index.html)。浏览器用例直接加载构建产物。

```sh
cd frontend
pnpm install --frozen-lockfile
pnpm run build
pnpm exec playwright install chromium
pnpm test
cd ..
uv run --no-sync python tests/integration/host_runner.py --browser
```

| 检查 | 环境与范围 |
| --- | --- |
| [页面](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/tree/main/frontend/tests) | 浅深两色、390–1920 像素、可访问性、慢响应与操作反馈。有宿主源码时使用其 Bridge，单独检出时用替身 |
| [宿主](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/tests/integration/host_runner.py) | 临时 `ASTRBOT_ROOT`，真实插件管理器、消息、路由、重载和卸载。`--browser` 连接隔离后端 |
| [SDK](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/tests/integration/native_providers.py) | 本机模拟传输。离线测试不用真实凭据 |
| [中文评测](BENCHMARKS.md)与[规模测试](BENCHMARK_SCALE.md) | 真实模型需另行启用。诊断中去掉密钥、真实身份、正文、向量和认证链接 |

- 导航和文案变更同步[中文](zh/webui.md)与[英文](en/webui.md)指南。接口变更同步 [API](API.md) 和 TypeScript 类型。
- 在 `frontend` 运行 `pnpm screenshots` 生成演示截图。要覆盖常规文档图，先在 PowerShell 设置 `$env:YUNJIAN_DOCS='1'`。其他示例在同一演示环境单独拍摄。
- [CI](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/.github/workflows/ci.yml) 包含 Linux 浏览器依赖安装、跨平台核心测试和宿主版本矩阵。Windows 上游符号链接测试可能因 WinError 1314 跳过或失败。

## 打包

[打包脚本](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/scripts/package.py)读取 **Git 索引**。先检查 `git status` 和 `git diff --cached`，未暂存的修改不会打包。用完整源码包重建时，在干净的解压目录执行 `git init`，核对后 `git add .`，无需提交。

```sh
uv run --no-sync python scripts/package.py --source
uv run --no-sync python tests/integration/host_runner.py --browser --archive dist/astrbot_plugin_yunjian_memory-1.9.1.zip
```

- 默认输出运行 ZIP 和 `dist/SHA256SUMS.txt`，`--source` 额外生成完整源码包。验收时将上例中的版本号换为实际版本。
- 每份包的压缩和展开体积均不得超过 16,000,000 字节。脚本还会检查路径、符号链接、疑似凭据、资源与版本。
- 核对已提交版本的仓库导出时，执行下列命令比较文件内容。外层目录和压缩方式不同可能导致 ZIP 摘要不同。

```sh
git archive --format=zip --prefix=astrbot_plugin_yunjian_memory-main/ -o export.zip HEAD
uv run --no-sync python scripts/package.py --source --check-export export.zip
```
