# 依赖与许可

云笺记忆的原创代码采用 [GNU AGPL 第 3 版](../LICENSE)，标识为 `AGPL-3.0-only`。完整对应源码含 [前端](../frontend)、[后端](../yun) 和 [构建脚本](../scripts/package.py)，可从 [公开仓库](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory) 克隆。安装 ZIP 为运行子集。重新分发或提供修改版的网络服务时请保留许可证、第三方声明和对应源码获取方式。

## 运行环境

| 项目 | 许可和版本依据 | 用途与分发方式 |
| --- | --- | --- |
| [AstrBot `>=4.30.0`，开发基线 4.30.5](https://github.com/AstrBotDevs/AstrBot/blob/v4.30.5/pyproject.toml) | 宿主声明 AGPL-3.0-or-later | 事件、用户、配置、模型、视图和日志。由宿主提供，插件包不含宿主源码 |
| [Python](https://docs.python.org/3/license.html) 3.12+、[SQLite](https://sqlite.org/copyright.html) | PSF 许可及所附声明，SQLite 核心为公有领域 | 使用标准库 sqlite3，FTS5 可选。无独立数据库服务 |
| [NumPy](https://github.com/numpy/numpy/blob/main/LICENSE.txt) ≥1.26 | BSD-3-Clause，具体轮子可能附带 BLAS 等其他许可 | 向量校验、归一化和分块相似度。通过宿主依赖管理安装 |
| [Pydantic](https://github.com/pydantic/pydantic/blob/main/LICENSE) ≥2.12.5 | MIT | 表单和模型输出验证。沿用宿主 Python 环境 |
| [tzdata](https://pypi.org/project/tzdata/) ≥2024.1 | [Apache-2.0](https://github.com/python/tzdata/blob/master/LICENSE) | 系统缺少 IANA 时区库时供 Python 标准库使用，覆盖 Windows 和精简容器 |
| Vue、Lucide、D3 | MIT 与 ISC，版本与来源见 [前端明细](FRONTEND_LICENSES.md) | 已构建到原生插件页面，随包附 [第三方声明](../views/dashboard/licenses.md) |

[requirements.txt](../requirements.txt) 列出三个直接依赖。由 AstrBot 提供的 HTTP、模型 SDK 等使用宿主已解析的版本。没有随包分发模型权重、第三方记忆插件或外部向量服务。使用在线模型须另行考虑服务条款、数据保留、费用及可用区域。

## 开发和测量

可选工具不随运行包分发。Python 测试用 [pytest](https://github.com/pytest-dev/pytest) 与 [pytest-asyncio](https://github.com/pytest-dev/pytest-asyncio)（MIT），静态检查用 [Ruff](https://github.com/astral-sh/ruff) 和 [Pyright](https://github.com/microsoft/pyright)（MIT），资源测量用 [psutil](https://github.com/giampaolo/psutil)（BSD-3-Clause）。隔离环境可用 [uv](https://github.com/astral-sh/uv)（MIT 或 Apache-2.0）。前端由 pnpm 锁定，使用 Vite、TypeScript 和 vue-tsc 构建，使用 Playwright、Chromium 和 axe-core 做浏览器及可访问性检查。开发依赖完整版本见 [锁文件](../frontend/pnpm-lock.yaml)。更新构建时应重新核对已打包模块和声明。

研究参考与使用范围见 [调研](RESEARCH.md)。抱着信笺与羽毛笔的少女图标使用 Image Gen 生成，插件和管理页使用同一张 [256 × 256 PNG](../logo.png)
