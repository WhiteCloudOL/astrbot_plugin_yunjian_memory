# 前端第三方许可

云笺记忆的源代码许可见 [LICENSE](../LICENSE)。前端构建时由 Vite 从实际打包模块生成 [完整第三方声明](../views/dashboard/licenses.md)，其中保留原始版权、授权和免责声明。分发或重新打包时，请保留该文件。

| 页面运行依赖 | 当前构建版本 | 作用 | 随附许可 |
| --- | --- | --- | --- |
| [Vue](https://github.com/vuejs/core) 的 `@vue/runtime-dom`、`@vue/runtime-core`、`@vue/reactivity`、`@vue/shared` | 3.5.47 | 组件渲染与状态管理 | MIT |
| [Lucide](https://github.com/lucide-icons/lucide) 的 `@lucide/vue` | 1.92.0 | 界面图标 | ISC，部分源自 [Feather](https://github.com/feathericons/feather) 的图标另附 MIT |
| [d3-force](https://github.com/d3/d3-force) | 3.0.1 | 按需加载的图谱布局 | ISC |
| [d3-dispatch](https://github.com/d3/d3-dispatch) | 3.0.2 | 图谱布局的事件分发 | ISC |
| [d3-quadtree](https://github.com/d3/d3-quadtree) | 3.0.1 | 布局空间索引 | ISC |
| [d3-timer](https://github.com/d3/d3-timer) | 3.0.2 | 布局计时 | ISC |

趋势图、衰减曲线和状态环由本项目使用 SVG 绘制。页面使用设备自带字体，图标和运行库都包含在本地构建产物中。AstrBot Bridge 由运行中的宿主注入。

构建与测试使用的 Vite、Vue 编译器与类型检查工具、TypeScript、Prettier、Playwright、Chromium 和 axe-core 不作为管理页运行时依赖分发。直接依赖见 [package.json](../frontend/package.json)，完整解析版本见 [pnpm-lock.yaml](../frontend/pnpm-lock.yaml)。更新依赖后重新构建，并核对表格与产物内的许可声明。
