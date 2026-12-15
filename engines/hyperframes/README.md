# HyperFrames 局部排版

入口为本目录的 [adapter.py](adapter.py)。`source_path` 指向局部工程中的 HTML 合成入口，图形坐标使用成片画布，局部第 0 帧对应包装起点。渲染使用已安装的 HyperFrames CLI，透明件输出 MOV。

竖屏口播旧流程在字体加载后测量每个 run，再将实测几何写回原生文字。沿用该流程时，在资产清单的 `text["0"].geometry` 中提供 `cx`、`baseline` 和顺序一致的 `runs`。每个 run 带 `text`、`size`、`ascent`、`descent` 和 `fontLoaded: true`。用 Profile 对应的实际字体测量。编译器核对文字、字号和加载状态后写入剪映。

需要独立图形时，HTML 只绘制背景、线条或装饰，移除可改字的可见绘制。将文字放入 MotionSpec 的 `text_slots`，将每个槽的测量结果放入 `slot_styles[slot_id].geometry`。每一帧都须让底图透出。旧 Skill 和测量脚本作为只读输入。

