# 依赖与许可

原创代码采用 [AGPL-3.0-only](../LICENSE)。[公开仓库](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory)提供[前端](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/tree/main/frontend)、[后端](../yun)和[构建脚本](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/scripts/package.py)。安装包附有运行文件、文档与截图。重新分发或提供修改版网络服务时，请保留许可、第三方声明及对应源码获取方式。

## 运行环境

| 项目 | 许可和版本依据 | 用途与分发方式 |
| --- | --- | --- |
| [AstrBot `>=4.30.0`，开发基线 4.30.5](https://github.com/AstrBotDevs/AstrBot/blob/v4.30.5/pyproject.toml) | 宿主声明 AGPL-3.0-or-later | 事件、用户、配置、模型、视图和日志。由宿主提供，插件包不含宿主源码 |
| [Python](https://docs.python.org/3/license.html) 3.12+、[SQLite](https://sqlite.org/copyright.html) | PSF 许可及所附声明，SQLite 核心为公有领域 | 使用标准库 sqlite3，FTS5 可选。无独立数据库服务 |
| [NumPy](https://github.com/numpy/numpy/blob/main/LICENSE.txt) ≥1.26 | BSD-3-Clause，具体轮子可能附带 BLAS 等其他许可 | 向量校验、归一化和分块相似度。通过宿主依赖管理安装 |
| [Pydantic](https://github.com/pydantic/pydantic/blob/main/LICENSE) ≥2.12.5 | MIT | 表单和模型输出验证。沿用宿主 Python 环境 |
| [tzdata](https://pypi.org/project/tzdata/) ≥2024.1 | [Apache-2.0](https://github.com/python/tzdata/blob/master/LICENSE) | 系统缺少 IANA 时区库时供 Python 标准库使用，覆盖 Windows 和精简容器 |
| Vue、Lucide、D3 | MIT 与 ISC，版本与来源见 [前端明细](FRONTEND_LICENSES.md) | 已构建到原生插件页面，随包附 [第三方声明](../views/dashboard/licenses.md) |

[requirements.txt](../requirements.txt) 列出三个直接依赖。HTTP、模型 SDK 沿用宿主版本。包内无模型权重、第三方记忆插件或外部向量服务。使用在线模型前请确认服务条款、数据保留、费用和区域。

## 开发和测量

以下工具仅用于开发，不随运行包分发。

| 用途 | 工具 |
| --- | --- |
| 环境 | [uv](https://github.com/astral-sh/uv)（MIT 或 Apache-2.0） |
| 后端测试 | [pytest](https://github.com/pytest-dev/pytest)、[pytest-asyncio](https://github.com/pytest-dev/pytest-asyncio)（MIT） |
| 静态检查 | [Ruff](https://github.com/astral-sh/ruff)、[Pyright](https://github.com/microsoft/pyright)（MIT） |
| 资源测量 | [psutil](https://github.com/giampaolo/psutil)（BSD-3-Clause） |
| 前端构建与测试 | Vite、TypeScript、vue-tsc、Playwright、Chromium、axe-core，版本见 [pnpm 锁文件](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/frontend/pnpm-lock.yaml) |

插件图标由 Image Gen 生成，原件为 [256 × 256 PNG](../logo.png)。研究来源见[调研](RESEARCH.md)。
