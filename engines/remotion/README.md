# Remotion 图表与卡片

[适配器](adapter.py) 调用本地 Remotion CLI。`source_path` 指向注册 Composition 的入口文件，`spec_id` 对应 Composition ID。工程定义的宽、高、fps 和 durationInFrames 应与 MotionSpec 一致。源码、依赖、浏览器和字体须提前就绪。可通过 `REMOTION_BROWSER_EXECUTABLE` 指定本机 Chromium。

局部时间从第 0 帧开始。Composition 单独绘制卡片、图形和连线，可改标签交给 `text_slots`。透明件使用 PNG 帧、ProRes 4444 和带 alpha 的像素格式，成片回贴前再实测黑白底与全局帧区间。[渲染参数](https://www.remotion.dev/docs/cli/render)

商业项目由使用方按实际组织、用途及所用版本核对授权，并保留所适用的许可证记录。本框架的 CLI 探测仅检查本地程序，采购或付费渲染须另有项目授权。[Remotion 商业许可与条款](https://www.remotion.dev/docs/license)

