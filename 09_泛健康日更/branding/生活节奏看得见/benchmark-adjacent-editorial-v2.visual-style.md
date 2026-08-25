---
name: "体重节奏纸感编辑卡"
version: "2.0"
tags: ["竖屏健康卡", "黑白编辑", "程序化图表"]
author: "体重节奏研究所"
source_url: "local-observation://wechat-channels/public-account"
created: "2026-08-25"

style_prompt_short: >
  黑白纸张编辑卡，上方栏目带、中央原创小图表和超粗中文结论，以固定结构快速切换单一知识点。

style_prompt_full: >
  1080x1920 竖屏健康知识卡。背景为原创生成的冷灰白纸张颗粒 #EFEFEB，
  顶部用 #111111 实心黑带划分四个项目自有栏目。中央放置程序化原创微型图表，
  不使用任何标杆图片或人物。主结论使用超粗黑体居中，下方为英文栏目标签，
  再下方是自有品牌“体重节奏研究所”和原创口号。用 #C94F45、#B8A25A、#71817C
  仅给图表小面积强调。转场以硬切、短淡入和轻微缩放为主。不复制标杆账号的
  名称、栏目词、口号、插画、字体组合或原文。

colors:
  primary:
    - {name: "纸张灰白", hex: "#EFEFEB", role: "主背景"}
    - {name: "编辑黑", hex: "#111111", role: "顶部栏目与主文字"}
  accent:
    - {name: "砖红", hex: "#C94F45", role: "微型图表强调"}
  neutral:
    - {name: "辅助灰", hex: "#60605D", role: "英文标签与证据行"}

typography:
  display: {family: "Microsoft YaHei Bold", weight: "bold", style: "居中、大字号、紧凑"}
  body: {family: "Microsoft YaHei", weight: "regular", style: "短行居中"}
  caption: {family: "Be Vietnam Pro", weight: "bold", style: "大写英文栏目标签"}
  rules: ["每卡只有一个主结论", "不使用标杆账号手写字体", "不复制原英文译文"]

layout:
  grid: "8px 基础网格，中轴对称"
  alignment: "顶部四栏，其余元素居中"
  aspect_ratio: "9:16"
  notes: ["固定模板只替换图表和结论", "保留大面积空白"]

motion:
  transitions: ["hard cut", "brief fade", "slow 1.02x scale"]
  animation_style: "节制、无弹跳，图表先出现，结论后跟进"
  pacing: "每卡 6–9 秒，稳定口播节奏"
  audio_cues: ["轻微翻页音可选，不复制标杆音频"]

mood:
  keywords: ["理性", "简洁", "纸感", "可信"]
  era: "当代科普编辑设计"
  cultural_reference: "报刊栏目卡与健康数据备忘录"
  avoid: ["标杆账号名称", "标杆栏目词", "标杆口号", "标杆插画", "原文或原英译"]

assets:
  reference_images: []
  color_palette_image: {url: ""}
---

## Design Principles

复制可学习的结构规律，不复制可识别的创作表达。所有微型图表由程序绘制，公开文案仍经原创与医学门禁。

## Extraction Notes

基于 2026-08-25 对目标账号公开代表视频的开场、中段和结尾画面观察。仅记录抽象设计规律，未下载或引入其媒体。
