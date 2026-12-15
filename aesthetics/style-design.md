# 从内容到风格

先从稿子选一句普通叙述、一个真正需要记住的词和一个标题。记录观众已有知识、说话人的语态、每句容纳的信息量、气口和节拍。选同一段原片的亮帧、暗帧和主体移动最大的一帧，看色温、肤色、下巴与肩线、商品轮廓和文字可用空间。参考图可帮助说明字体性格与层级，记录出处和可用授权。

## 设计两个方向，必要时补第三个

风格设计由画面底味、剪辑节奏、版式骨架与包装形态、声音情绪、字体配色共同构成。禁止仅靠替换字体或颜色伪装多方案。

**去色盲测。** 将候选样稿去色并排播放。若两套方案的构图重心、字幕排法和运动方式仍然相似，必须重做或替换其中一套，再比较一次。

**同片段三场景比样。** 2–3 套风格样稿使用同一段真实口播，按同一时间码依次展示单行重点字幕、重点字词动画、两行文字先后出现并配图形或贴图。各方案同步同屏播放，供导演逐场景横向拍板。

候选对象可用 visual_direction 指定 grade、bottom_scrim 和 layout_archetype。interview-magazine 读取 lower_third 的 name 与 role，explainer-card 读取 eyebrow 与 visual_card（caption、items 和从零开始的 active_index），hook-conversion 读取 hook_banner。pacing_note 与 visual_note 在评审页展示。

例如茶叶观察课，平缓讲述可以让衬线字配暖色重点，保留手部动作与气口。步骤复现可以用黑体和冷色标变量，镜头在变量改变时切换。写明每个方向服务哪个观众、希望他记住什么，以及一条能在样帧上看见的差别。

- 字体分字幕与强调两角，选已授权字体。对细笔画先试局部阴影；高频纹理下试细描边或移位，再看手机尺寸下的笔画空隙。
- 在原片上检查主色和强调色，文字区域平均相对亮度的对比度建议至少 4.5∶1。亮点、肤色或商品包装撞色时换位、换色或加底，再抽一帧检查。均值会掩盖局部低对比。
- 确认每分钟多少次强调、最长停留多久、哪段留白。把人脸、肩线、商品标签划为保护区，逐帧确认主体移动后仍可读。
- 字号标定按证据选：talking_head_measured 用实测字形框与画面占比，editorial_em 以字体 em 和基线校准，montage_canvas 按画幅保存像素与剪映字号换算。横竖屏各自测量。
- allowed_engines 写实际允许的路线：普通字幕用 native；复杂测宽用 hyperframes；变量图解用 remotion；独立片头用 openfilm。写明哪些句子需要原声停顿，音乐何时闪避，哪些变化值得用音效提示。

## 看样与拍板

复制 tests/fixtures/style-candidates-sample.json，保持各方案的 canvas、sample_text 和取帧时间一致。候选的 palette 前两项分别为字幕色、强调色；可用相对候选文件的 font_path 指定本次样帧字体。用 style-preview 的 --frame 叠原片，未传素材时用灰底排版。逐个打开样帧看保护区，在 style-board.html 对照设计理由、字体和可读性。记录导演所选 ID、镜头时间码和修改意见。样帧用于确认静态设计，声音与动效节奏进入剪辑后审听审看。

按 README 的 selected.json 格式引用选定候选。固化需要 sector、audio_policy 和 style.strategy；montage_canvas 在 style.formats 填目标画幅的实测标定值。已有完整契约也可直接给 profile-init 传含 profile、style 两个对象的 JSON，并可附 name、rationale。Profile 只保存可重定位字体名或资源相对路径，禁用本机用户目录。profile-init 在 profiles/<profile_id>/ 生成配置、样式与案例模板，已有同名目录需显式 --force；profile-check 通过后，把选定 ID 写入 EditPlan，在 cases/examples.md 留下导演意见和成片实测结果，进入收证据。

先用[全片气质与预算](tone-and-budget.md)定位本稿的留白与强调；审片后按[正反例对照](taste-calibration.md)记录同一语义点的修改。
