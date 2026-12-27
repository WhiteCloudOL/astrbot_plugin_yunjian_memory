# 前端第三方许可

项目许可见 [LICENSE](../LICENSE)。Vite 按实际打包模块生成[第三方声明](../views/dashboard/licenses.md)，分发时请保留完整的版权、许可和免责声明。

| 页面运行依赖 | 当前构建版本 | 作用 | 随附许可 |
| --- | --- | --- | --- |
| [Vue](https://github.com/vuejs/core) 的 `@vue/runtime-dom`、`@vue/runtime-core`、`@vue/reactivity`、`@vue/shared` | 3.5.47 | 组件渲染与状态管理 | MIT |
| [Lucide](https://github.com/lucide-icons/lucide) 的 `@lucide/vue` | 1.92.0 | 界面图标 | ISC，部分源自 [Feather](https://github.com/feathericons/feather) 的图标另附 MIT |
| [d3-force](https://github.com/d3/d3-force) | 3.0.1 | 按需加载的图谱布局 | ISC |
| [d3-dispatch](https://github.com/d3/d3-dispatch) | 3.0.2 | 图谱布局的事件分发 | ISC |
| [d3-quadtree](https://github.com/d3/d3-quadtree) | 3.0.1 | 布局空间索引 | ISC |
| [d3-timer](https://github.com/d3/d3-timer) | 3.0.2 | 布局计时 | ISC |

趋势、衰减和状态图由本地 SVG 绘制。页面使用系统字体，图标与运行库随包提供，AstrBot Bridge 由宿主注入。

构建和测试工具不随页面分发。依赖见 [package.json](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/frontend/package.json) 和 [pnpm-lock.yaml](https://github.com/WhiteCloudOL/astrbot_plugin_yunjian_memory/blob/main/frontend/pnpm-lock.yaml)。更新后请重新构建，核对表格与许可声明。
