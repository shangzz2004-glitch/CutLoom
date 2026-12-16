# 通用剪辑审美母版

母版决定观众此刻要听清什么、看清什么，以及何时把注意力还给主体。语义完整、焦点唯一、稳定可读和气口连贯可跨题材复用。Profile 保存字体、色板、画幅标定、声音规格与可用引擎。同一 Profile 换稿，重新判断每段的停留和强调。

## AI 导演的五步决策链

1. 全片气质定调。读全稿、听原声，用一句话指出情绪落点和观众需要记住的判断。[气质与预算](tone-and-budget.md)
2. 内容取舍与气口。圈出条件、证据和结论，回听剪口两侧，把蓄势和词尾留在时间线上。[内容取舍](content-triage.md) · [视听节奏](pacing-and-breathing.md)
3. 视觉预算与留白分配。先标需要观众移开主体视线的少数区间，其余段落保留表情、动作或普通字幕。需要选新皮肤时，用同段原片比样。[气质与预算](tone-and-budget.md) · [风格设计](style-design.md)
4. 语义空间映射与体量。先排阅读顺序，再在目标画幅量主体边界、字宽和运动余量。[句间关系](discourse-to-layout.md) · [构图与文字体量](composition-and-scale.md)
5. 交付前硬红线与品味双检。逐剪口查事实与工程，连看整段查焦点与呼吸。审片后保存同一语义落点的前后版本。[双层拦截清单](negative-rules.md) · [审片对照与蒸馏](taste-calibration.md)

确定句间关系后，按包装内容与 Profile 选择引擎和图解母版。[按内容选择框架](framework-selection.md)

## 同一段话怎么比三种剪法

发散时先写明观众要看清什么，再给同一段话提交至少两种实际剪法。可以在对比词起音处呈现双栏，也可以只缓推人物，或把这口气留给表情。用 `generate_proposals(context)` 可从词稿、关系词、画面描述和已绑定镜头的标签起草三案；传入自己的提案也走同一个裁决入口。

从仓库根目录运行下例。原始提案、当时的 Profile 规则、每案命中原因与可回写参数都保存在新文件里。

```sh
editing-kit council-review tests/fixtures/council-review.json --profile commercial-montage --platform douyin --out council-record.json --json
```

样例中，右侧卡片碰到抖音按钮区被退回，双栏图解降为原生花字，缓推配安全区内短句的提案获选。审片时按定案的成片词锚对照片段，查看其余两案为什么退回或降级。[三案输入](../tests/fixtures/council-review.json) · [逐案定案记录](../docs/examples/council-record.json)
