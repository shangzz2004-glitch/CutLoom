# OpenFilm 代码片头

[适配器](adapter.py) 接受工程入口 `film.html`。工程按 MotionSpec 提供完整局部时长、画幅与帧率，可改标题留在原生文字槽。运行时在输出目录下的私有工程副本内调用 `openfilm look` 检查首尾时刻，再调用 `openfilm render --out … --fps …`。OpenFilm 可能为首次预览启动自己的 Studio。

透明叠加使用 `--alpha` 生成 MOV，适配器对渲染件重新解码。独立的全屏片头或概念短片可以在 MotionSpec 指定 `requires_alpha: false` 并输出 MP4。包装标记为 `over_person` 或具有人物保护区时，回贴须通过透明校验。

