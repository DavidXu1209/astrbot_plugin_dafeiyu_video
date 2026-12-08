import asyncio
import importlib.util
import json
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).parent
spec = importlib.util.spec_from_file_location(
    "dafeiyu_test_plugin", ROOT / "main.py", submodule_search_locations=[str(ROOT)]
)
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)
from dafeiyu_test_plugin.video import (
    PreparedVideo,
    VideoError,
    extract_link,
    parse_item,
    validate_url,
)


class ParserTests(unittest.TestCase):
    def test_share_text(self):
        self.assertEqual(
            extract_link("好好笑 https://v.douyin.com/AbC/。复制打开抖音"),
            "https://v.douyin.com/AbC/",
        )

    def test_card_repr(self):
        self.assertEqual(
            extract_link("{'url': 'https://v.douyin.com/AbC/'}"),
            "https://v.douyin.com/AbC/",
        )

    def test_lookalike_rejected(self):
        self.assertIsNone(extract_link("https://v.douyin.com.evil.test/a"))

    def test_private_and_credentials_rejected(self):
        for url in [
            "http://127.0.0.1/a",
            "https://v.douyin.com@evil.test/a",
            "file:///etc/passwd",
            "https://www.douyin.com:9000/video/1",
        ]:
            with self.assertRaises(VideoError):
                validate_url(url, resolve=False)

    def test_media_allowlist(self):
        self.assertEqual(
            validate_url("https://v3.douyinvod.com/a.mp4", media=True, resolve=False),
            "https://v3.douyinvod.com/a.mp4",
        )
        with self.assertRaises(VideoError):
            validate_url(
                "https://v3.douyinvod.com.evil.test/a", media=True, resolve=False
            )

    def test_private_dns_rejected(self):
        with (
            patch(
                "dafeiyu_test_plugin.video.socket.getaddrinfo",
                return_value=[(2, 1, 6, "", ("127.0.0.1", 443))],
            ),
            self.assertRaises(VideoError),
        ):
            validate_url("https://www.douyin.com/video/1")

    def test_nested_json_and_id(self):
        item = {
            "aweme_id": "1234567890123",
            "desc": "title } text",
            "video": {"play_addr": {"url_list": ["https://v3.douyinvod.com/a"]}},
        }
        page = (
            "<script>window._ROUTER_DATA = "
            + json.dumps(
                {
                    "loaderData": {
                        "video_(id)/page": {"videoInfoRes": {"item_list": [item]}}
                    }
                }
            )
            + ";</script>"
        )
        self.assertEqual(parse_item(page, "1234567890123"), item)
        with self.assertRaises(VideoError):
            parse_item(page, "9234567890123")

    def test_image_post_item_and_urls(self):
        from dafeiyu_test_plugin.video import image_urls
        item = {
            "aweme_id": "1234567890123",
            "desc": "图文",
            "images": [
                {"url_list": ["https://p3.douyinpic.com/a.webp", "https://p3.douyinpic.com/a.jpeg?x=1"]},
                {"url_list": ["https://p9.douyinpic.com/b.webp"]},
                {"url_list": []},
            ],
        }
        page = "window._ROUTER_DATA = " + json.dumps(
            {"loaderData": {"note_(id)/page": {"videoInfoRes": {"item_list": [item]}}}}
        )
        self.assertEqual(parse_item(page, "1234567890123"), item)
        self.assertEqual(
            image_urls(item),
            ["https://p3.douyinpic.com/a.jpeg?x=1", "https://p9.douyinpic.com/b.webp"],
        )
        self.assertEqual(image_urls({"video": {}}), [])
        self.assertEqual(
            validate_url("https://p3-sign.douyinpic.com/x.jpeg", media=True, resolve=False),
            "https://p3-sign.douyinpic.com/x.jpeg",
        )

    def test_shell_is_not_video(self):
        for page in [
            "<html>challenge</html>",
            'window._ROUTER_DATA = {"loaderData":{}};',
        ]:
            with self.assertRaises(VideoError):
                parse_item(page, "1234567890123")


class Event:
    unified_msg_origin = "test:FriendMessage:owner"
    message_str = "分享 https://v.douyin.com/AbC/"
    private = True
    sender = "owner"

    def get_platform_name(self):
        return "aiocqhttp"

    def is_private_chat(self):
        return self.private

    def get_sender_id(self):
        return self.sender

    def get_self_id(self):
        return "bot"

    def get_messages(self):
        return []


class FakeConv:
    persona_id = "dafeiyu"
    history = json.dumps([
        {"role": "user", "content": "在吗"},
        {"role": "assistant", "content": [{"type": "text", "text": "干嘛"}]},
    ])


class HookTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.vision = types.SimpleNamespace(get_current_key=lambda: "test-key")
        self.observer = AsyncMock(return_value="小猫扑过去又滑倒了。")
        patcher = patch.object(module, "observe", self.observer)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.send_message = AsyncMock(return_value=True)
        self.chat = types.SimpleNamespace(
            text_chat=AsyncMock(return_value=types.SimpleNamespace(completion_text="笑死我了\n这猫是你吧"))
        )
        self.pairs = AsyncMock()
        cm = types.SimpleNamespace(
            get_curr_conversation_id=AsyncMock(return_value="cid-1"),
            get_conversation=AsyncMock(return_value=FakeConv()),
            add_message_pair=self.pairs,
        )
        pm = types.SimpleNamespace(
            get_persona=AsyncMock(return_value=types.SimpleNamespace(system_prompt="你是大肥鱼"))
        )
        context = types.SimpleNamespace(
            get_provider_by_id=lambda x: self.vision,
            get_using_provider=lambda umo=None: self.chat,
            send_message=self.send_message,
            conversation_manager=cm,
            persona_manager=pm,
        )
        self.plugin = module.DafeiyuVideo(context, {"owner_qq": "owner"})
        self.event = Event()
        self.media = PreparedVideo(
            "123", "cat", ["data:image/jpeg;base64,AA"], "哎呀", "transcribed", 12
        )

    def req(self, prompt="https://v.douyin.com/AbC/"):
        return types.SimpleNamespace(prompt=prompt, system_prompt="原人设")

    async def drain(self):
        await asyncio.wait_for(self.plugin._queue.join(), 5)

    async def test_quick_reply_then_reaction_in_background(self):
        req = self.req()
        with patch.object(module, "prepare", return_value=self.media):
            await self.plugin.shared_video(self.event, req)
            # the chat turn is not held: it only gets the "still watching" hint
            self.assertIn("还在看", req.system_prompt)
            self.observer.assert_not_awaited()
            await self.drain()
        self.observer.assert_awaited_once()
        sent = [c.args[1] for c in self.send_message.await_args_list]
        self.assertEqual(len(sent), 2)  # two lines -> two messages
        kw = self.chat.text_chat.await_args.kwargs
        self.assertIn("你是大肥鱼", kw["system_prompt"])
        self.assertIn("小猫", kw["system_prompt"])
        self.assertEqual(kw["contexts"][-1], {"role": "assistant", "content": "干嘛"})
        self.pairs.assert_awaited_once()

    async def test_whale_girl_video_is_her(self):
        self.observer.return_value = "是鲸鱼娘，蓝色长发女孩在雪地里转圈。"
        with patch.object(module, "prepare", return_value=self.media):
            await self.plugin.shared_video(self.event, self.req())
            await self.drain()
        kw = self.chat.text_chat.await_args.kwargs
        self.assertIn("也就是你自己这个样子", kw["system_prompt"])

    async def test_ordinary_video_is_not_her(self):
        with patch.object(module, "prepare", return_value=self.media):
            await self.plugin.shared_video(self.event, self.req())
            await self.drain()
        kw = self.chat.text_chat.await_args.kwargs
        self.assertNotIn("也就是你自己这个样子", kw["system_prompt"])

    def test_title_hashtags_flag_her(self):
        self.assertTrue(module.looks_like_her("我会找到逆转时间的办法 #DeepSeek #wallpaper", ""))
        self.assertFalse(module.looks_like_her("小猫摔倒", "一只猫"))

    async def test_follow_up_turns_get_the_observation(self):
        with patch.object(module, "prepare", return_value=self.media):
            await self.plugin.shared_video(self.event, self.req())
            await self.drain()
        self.event.message_str = "那只猫好蠢"
        req = self.req("那只猫好蠢")
        await self.plugin.shared_video(self.event, req)
        self.assertIn("小猫", req.system_prompt)

    async def test_cached_link_answers_directly(self):
        with patch.object(module, "prepare", return_value=self.media) as get:
            await self.plugin.shared_video(self.event, self.req())
            await self.drain()
            req = self.req()
            await self.plugin.shared_video(self.event, req)
        self.assertEqual(get.call_count, 1)
        self.assertIn("小猫", req.system_prompt)
        self.assertIn("不要输出分析报告", req.system_prompt)

    async def test_share_caption_is_bound_to_its_own_reaction_and_not_cached(self):
        link = "https://v.douyin.com/AbC/"
        card = type("Json", (), {"data": json.dumps({"url": link, "title": "作者写的标题"})})()
        comment = type("Plain", (), {"text": "看它最后一下"})()
        self.event.get_messages = lambda: [card, comment]
        self.event.message_str = ""
        with patch.object(module, "prepare", return_value=self.media) as get:
            await self.plugin.shared_video(self.event, self.req(""))
            await self.drain()
            kwargs = self.chat.text_chat.await_args.kwargs
            self.assertIn(comment.text, kwargs["prompt"])
            self.assertNotIn("作者写的标题", kwargs["prompt"])
            self.assertNotIn(comment.text, kwargs["system_prompt"])
            old = comment.text
            comment.text = "周末想试试"
            self.plugin._recent[self.event.unified_msg_origin][1] = "别的视频"
            req = self.req("")
            await self.plugin.shared_video(self.event, req)
            self.assertIn(comment.text, req.prompt)
            self.assertNotIn(old, req.prompt + req.system_prompt)
            self.assertIn("小猫", self.plugin._recent[self.event.unified_msg_origin][1])
            self.assertEqual(get.call_count, 1)
            self.chat.text_chat.assert_awaited_once()

    async def test_same_link_while_pending(self):
        link = "https://v.douyin.com/AbC/"
        with patch.object(module, "prepare", return_value=self.media):
            self.event.message_str = "看这只猫 " + link
            await self.plugin.shared_video(self.event, self.req(self.event.message_str))
            self.event.message_str = "尤其是最后一下 " + link
            req = self.req()
            await self.plugin.shared_video(self.event, req)
            self.assertIn("还在看", req.system_prompt)
            self.event.message_str = link
            await self.plugin.shared_video(self.event, self.req())
            await self.drain()
        self.assertEqual(len(self.plugin._attempts), 1)
        self.chat.text_chat.assert_awaited_once()
        self.assertIn("尤其是最后一下", self.chat.text_chat.await_args.kwargs["prompt"])

    async def test_several_videos_queue_up(self):
        links = ["https://v.douyin.com/A1/", "https://v.douyin.com/B2/", "https://v.douyin.com/C3/"]
        with patch.object(module, "prepare", return_value=self.media) as get:
            for link in links:
                self.event.message_str = link
                await self.plugin.shared_video(self.event, self.req(link))
            await self.drain()
        self.assertEqual(get.call_count, 3)
        self.assertEqual(self.chat.text_chat.await_count, 3)

    async def test_queue_full_says_busy(self):
        self.plugin._queue = asyncio.Queue(maxsize=1)
        self.plugin._queue.put_nowait(("x", "y"))
        req = self.req()
        await self.plugin.shared_video(self.event, req)
        self.assertIn("没排上", req.system_prompt)

    async def test_other_sender_ignored(self):
        self.event.sender = "stranger"
        req = self.req()
        await self.plugin.shared_video(self.event, req)
        self.assertEqual(req.system_prompt, "原人设")

    async def test_group_ignored(self):
        self.event.private = False
        req = self.req()
        await self.plugin.shared_video(self.event, req)
        self.assertEqual(req.system_prompt, "原人设")

    async def test_failure_does_not_fabricate(self):
        with patch.object(module, "prepare", side_effect=VideoError("link_blocked")):
            await self.plugin.shared_video(self.event, self.req())
            await self.drain()
        self.observer.assert_not_awaited()
        kw = self.chat.text_chat.await_args.kwargs
        self.assertIn("未看到视频内容", kw["system_prompt"])
        self.send_message.assert_awaited()

    async def test_rate_limited(self):
        import time
        self.plugin._attempts.extend([time.monotonic()] * 12)
        req = self.req()
        await self.plugin.shared_video(self.event, req)
        self.assertIn("达到上限", req.system_prompt)
        self.assertTrue(self.plugin._queue.empty())

    async def test_no_link_is_unchanged(self):
        self.event.message_str = "你好"
        req = self.req("你好")
        await self.plugin.shared_video(self.event, req)
        self.assertEqual(req.system_prompt, "原人设")
        self.send_message.assert_not_awaited()

    async def test_reaction_model_failure_is_quiet(self):
        self.chat.text_chat.side_effect = RuntimeError("down")
        with patch.object(module, "prepare", return_value=self.media):
            await self.plugin.shared_video(self.event, self.req())
            await self.drain()
        self.send_message.assert_not_awaited()

    async def test_send_failure_does_not_stop_queue(self):
        self.send_message.side_effect = RuntimeError("network glitch")
        with patch.object(module, "prepare", return_value=self.media) as get:
            for link in ["https://v.douyin.com/A1/", "https://v.douyin.com/B2/"]:
                self.event.message_str = link
                await self.plugin.shared_video(self.event, self.req(link))
            await self.drain()
        self.assertEqual(get.call_count, 2)


class FakeResp:
    def __init__(self, status, data):
        self.status, self._data = status, data

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def json(self, content_type=None):
        return self._data


class ObserveTests(unittest.IsolatedAsyncioTestCase):
    def media(self, sheet="QUJD"):
        return PreparedVideo("1", "t", ["data:image/jpeg;base64,AA", "data:image/jpeg;base64,BB"], "", "transcribed", 3, sheet)

    def session(self, replies, seen):
        class Sess:
            def __init__(self, *a, **k): pass
            async def __aenter__(self): return self
            async def __aexit__(self, *a): return False
            def post(self, url, headers=None, json=None):
                seen.append((json["model"], [p["image_url"]["url"] for p in json["messages"][1]["content"][1:]]))
                return replies.pop(0)
        return Sess

    async def test_falls_back_to_single_sheet_when_overloaded(self):
        busy = {"error": {"code": "1305", "message": "访问量过大"}}
        ok = {"choices": [{"message": {"content": "猫摔倒了"}}]}
        seen = []
        replies = [FakeResp(429, busy), FakeResp(200, ok)]
        prov = types.SimpleNamespace(get_current_key=lambda: "k")
        with patch.object(module.aiohttp, "ClientSession", self.session(replies, seen)), patch.object(module.asyncio, "sleep", AsyncMock()):
            text = await module.observe(prov, self.media())
        self.assertEqual(text, "猫摔倒了")
        self.assertEqual([m for m, _ in seen], ["glm-4.6v-flash", "glm-4v-flash"])
        self.assertEqual(seen[1][1], ["QUJD"])

    async def test_never_uses_paid_models_and_gives_up(self):
        bad = {"error": {"code": "1210"}}
        seen = []
        replies = [FakeResp(400, bad) for _ in range(3)]
        prov = types.SimpleNamespace(get_current_key=lambda: "k")
        with patch.object(module.aiohttp, "ClientSession", self.session(replies, seen)), patch.object(module.asyncio, "sleep", AsyncMock()):
            with self.assertRaises(VideoError):
                await module.observe(prov, self.media())
        self.assertTrue(all(m in ("glm-4.6v-flash", "glm-4v-flash") for m, _ in seen))
        self.assertEqual(len(seen), 3)

    async def test_image_post_read_picture_by_picture(self):
        busy = {"error": {"code": "1305"}}
        media = PreparedVideo("1", "t", ["data:image/jpeg;base64,AA", "data:image/jpeg;base64,BB", "data:image/jpeg;base64,CC"], "", "image_post", 0, "SHEET")
        seen = []
        replies = [FakeResp(429, busy)] + [FakeResp(200, {"choices": [{"message": {"content": f"第{i}张"}}]}) for i in range(3)]
        prov = types.SimpleNamespace(get_current_key=lambda: "k")
        with patch.object(module.aiohttp, "ClientSession", self.session(replies, seen)):
            text = await module.observe(prov, media)
        self.assertEqual([f for _, f in seen[1:]], [["AA"], ["BB"], ["CC"]])
        self.assertTrue(text.startswith("图1：第0张"))
        self.assertIn("图3：", text)

    async def test_first_try_success(self):
        seen = []
        replies = [FakeResp(200, {"choices": [{"message": {"content": "好看"}}]})]
        prov = types.SimpleNamespace(get_current_key=lambda: "k")
        with patch.object(module.aiohttp, "ClientSession", self.session(replies, seen)):
            self.assertEqual(await module.observe(prov, self.media()), "好看")
        self.assertEqual(len(seen), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
