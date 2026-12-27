# 大肥鱼一起看视频

![Python](https://img.shields.io/badge/Python-3.10%2B-blue) ![Engine](https://img.shields.io/badge/Engine-AstrBot-green) ![Platform](https://img.shields.io/badge/Platform-QQ-lightgrey) ![Plugin](https://img.shields.io/badge/Plugin-Douyin-orange) ![License](https://img.shields.io/badge/License-MIT-yellow)

主人在 QQ 私聊中直接发送抖音链接或完整分享文案即可。
插件使用抖音网站发放的匿名 Cookie 读取公开视频，下载原始播放内容，采样全片及结尾画面，并以本地 whisper.cpp 识别中文台词。
免费 GLM-4.6V-Flash 读取画面和台词，原聊天模型继续按现有人设自然接话；不向用户发送后台分析报告。
不读取浏览器登录状态，不导出 Cookie，不调用收费的解析服务或语音识别服务，不充值。

当前仅处理已配置主人的 QQ 私聊，每条最多三分钟、60 MiB，每小时最多十二次读取，单次最多约160秒。
v0.2.0 起：收到新链接时她用自己的口气先回一句（不再用固定垫话），视频在后台排队读取（最多排 3 条），读完后她主动发来反应，并写进聊天记录；读取期间聊天不受影响。也支持图文/幻灯片作品（最多 9 张图）。
画面为抽样而非逐帧理解；自动台词可能有误。链接失效、私密作品、平台限制或超限时明确说明没能打开，不编造内容。
只缓存本会话最近八条观察结果三十分钟，不持久保存视频和台词；临时媒体处理结束后删除。

测试：在 AstrBot 实例环境、`PYTHONPATH` 指向 core 时运行 `python -B test_video.py`。
`owner_qq` 沿用现有主人身份；`whisper_exe` 与 `whisper_model` 指向校验过的本地运行文件。
复用已配置的 `zhipu/glm-4v-flash` 提供商凭据，仅向官方接口调用固定免费模型 `glm-4.6v-flash`，不改变日常聊天提供商，也不回退到收费视觉模型。

许可证：MIT，见 [LICENSE](LICENSE)。
