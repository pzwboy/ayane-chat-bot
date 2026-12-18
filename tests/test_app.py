import json
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from botpy.connection import ConnectionState

from app import (
    AyaneBot,
    ConversationHistory,
    Decision,
    DeepSeekChat,
    GroupMessageEvent,
    Settings,
    clean_message,
    member_label,
    parse_decision,
)


def settings(**overrides):
    values = {
        "qq_appid": "appid",
        "qq_secret": "secret",
        "deepseek_api_key": "key",
        "history_turns": 2,
    }
    values.update(overrides)
    return Settings(**values)


class FakeMessage:
    def __init__(self, message_id, content):
        self.id = message_id
        self.content = content
        self.replies = []

    async def reply(self, **kwargs):
        self.replies.append(kwargs)


class FakeGroupMessage:
    def __init__(self, message_id, content, group="g1", member="m1"):
        self.id = message_id
        self.content = content
        self.group_openid = group
        self.author = type("A", (), {"member_openid": member})()
        self.replies = []

    async def reply(self, **kwargs):
        self.replies.append(kwargs)


class FakeAI:
    def __init__(self, *decisions):
        self.decisions = list(decisions)
        self.calls = []

    async def respond(self, content, history, direct=True, must_reply=False):
        self.calls.append((content, history, direct))
        return self.decisions.pop(0)

    async def close(self):
        pass


class FakeResponse:
    def __init__(self, result=None, status=200, body=None):
        self.result = result
        self.status = status
        self._body = body if body is not None else json.dumps(result)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass

    async def json(self):
        return self.result

    async def text(self):
        return self._body


class FakeSession:
    closed = False

    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def post(self, url, **kwargs):
        snapshot = dict(kwargs)
        snapshot["json"] = json.loads(json.dumps(kwargs["json"]))
        self.calls.append((url, snapshot))
        return self.responses.pop(0)


def ok_response(content='{"send":true,"message":"嗯"}'):
    return FakeResponse(
        {"choices": [{"message": {"content": content}, "finish_reason": "stop"}]}
    )


def empty_response():
    return FakeResponse(
        {"choices": [{"message": {"content": ""}, "finish_reason": "stop"}]}
    )


class CoreTests(unittest.TestCase):
    def test_parse_reply_and_silence(self):
        self.assertEqual(
            parse_decision('{"send":true,"message":" 要一起画画吗？ "}'),
            Decision(True, "要一起画画吗？"),
        )
        self.assertEqual(
            parse_decision('{"send":false,"message":"ignored"}'),
            Decision(False, ""),
        )
        self.assertEqual(
            parse_decision('{"send":false,"message":"你好"}', always_reply=True),
            Decision(True, "你好"),
        )
        with self.assertRaises(ValueError):
            parse_decision('{"send":true,"message":""}')

    def test_parse_tolerates_non_strict_output(self):
        self.assertEqual(
            parse_decision('```json\n{"send": true, "message": "好看"}\n```'),
            Decision(True, "好看"),
        )
        self.assertEqual(
            parse_decision('我觉得：{"send": true, "message": "在的"} 就这样'),
            Decision(True, "在的"),
        )
        self.assertEqual(
            parse_decision("小明：这个颜色好特别"),
            Decision(True, "小明：这个颜色好特别"),
        )
        with self.assertRaises(ValueError):
            parse_decision("   ")
        self.assertEqual(
            parse_decision('{send: true, message: "在的"}'), Decision(True, "在的")
        )

    def test_custom_api_platform_overrides_defaults(self):
        env = {"QQ_APPID": "id", "QQ_SECRET": "s", "API_KEY": "custom"}
        with patch.dict("os.environ", env, clear=True):
            loaded = Settings.from_env()
        self.assertEqual(loaded.deepseek_api_key, "custom")
        self.assertEqual(loaded.deepseek_base_url, "https://api.deepseek.com")
        self.assertEqual(loaded.deepseek_model, "deepseek-flash")

        env.update(
            {
                "API_BASE_URL": "https://example.com/v1/",
                "API_MODEL": "qwen-plus",
            }
        )
        with patch.dict("os.environ", env, clear=True):
            custom = Settings.from_env()
        self.assertEqual(custom.deepseek_base_url, "https://example.com/v1")
        self.assertEqual(custom.deepseek_model, "qwen-plus")

    def test_clean_message(self):
        self.assertEqual(clean_message(" <@!123>  你好 ", 20), "你好")
        self.assertEqual(clean_message("abcdef", 3), "abc")
        self.assertEqual(clean_message(None, 3), "")

    def test_history_is_bounded(self):
        history = ConversationHistory(turns=2)
        for index in range(3):
            history.add("chat", f"u{index}", f"a{index}")
        messages = history.get("chat")
        self.assertEqual(len(messages), 4)
        self.assertEqual(messages[0]["content"], "u1")
        self.assertEqual(messages[-1]["content"], "a2")

    def test_history_can_be_disabled(self):
        history = ConversationHistory(turns=0)
        history.add("chat", "u", "a")
        self.assertEqual(history.get("chat"), [])

    def test_settings_validation(self):
        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaisesRegex(ValueError, "QQ_APPID"):
                Settings.from_env()
        env = {
            "QQ_APPID": "id",
            "QQ_SECRET": "secret",
            "DEEPSEEK_API_KEY": "key",
            "HISTORY_TURNS": "0",
            "AI_DECIDE_REPLY": "false",
            "GROUP_AMBIENT_REPLY": "true",
        }
        with patch.dict("os.environ", env, clear=True):
            loaded = Settings.from_env()
        self.assertEqual(loaded.history_turns, 0)
        self.assertFalse(loaded.ai_decide_reply)
        self.assertTrue(loaded.group_ambient_reply)

    def test_token_saving_defaults(self):
        env = {"QQ_APPID": "id", "QQ_SECRET": "s", "DEEPSEEK_API_KEY": "k"}
        with patch.dict("os.environ", env, clear=True):
            loaded = Settings.from_env()
        self.assertTrue(loaded.group_ambient_reply)
        self.assertEqual(loaded.history_turns, 4)
        self.assertEqual(loaded.max_input_chars, 500)
        self.assertEqual(loaded.ambient_cooldown, 15)

    def test_group_message_parser_registered(self):
        state = ConnectionState(lambda *args: None, None)
        self.assertIn("group_message_create", state.parsers)
        self.assertIn("group_at_message_create", state.parsers)

        dispatched = []
        state._dispatch = lambda event, obj=None: dispatched.append((event, obj))
        state.parsers["group_message_create"](
            {
                "id": "evt",
                "d": {
                    "id": "m1",
                    "content": "<@42> 在吗",
                    "group_openid": "g1",
                    "author": {
                        "member_openid": "u1",
                        "username": "小明",
                        "member_nickname": "明明",
                    },
                    "mentions": [{"member_openid": "42", "is_you": True}],
                },
            }
        )
        event, message = dispatched[0]
        self.assertEqual(event, "group_message_create")
        self.assertIsInstance(message, GroupMessageEvent)
        self.assertEqual(message.group_openid, "g1")
        self.assertEqual(message.member_openid, "u1")
        self.assertEqual(message.name, "明明")
        self.assertTrue(message.addressed_to_bot)
        self.assertEqual(clean_message(message.content, 20), "在吗")


class AsyncTests(unittest.IsolatedAsyncioTestCase):
    async def test_group_key_and_addressing(self):
        bot = AyaneBot(settings())
        group_message = FakeGroupMessage("1", "<@!42> 你好")
        self.assertEqual(bot._group_key(group_message), "group:g1")
        self.assertEqual(member_label("abc123xy"), "成员23xy")
        self.assertEqual(member_label(None), "群成员")

        self.assertTrue(bot._called_by_name("Ayane 你觉得呢"))
        self.assertTrue(bot._called_by_name("绫音在吗"))
        self.assertFalse(bot._called_by_name("今天好热"))
        await bot.close()

    async def test_deepseek_single_request(self):
        session = FakeSession(ok_response('{"send":true,"message":"这是什么颜色？"}'))
        chat = DeepSeekChat(settings())
        chat._session = session
        history = [{"role": "user", "content": "之前的话"}]
        decision = await chat.respond("现在的话", history)
        self.assertEqual(decision, Decision(True, "这是什么颜色？"))
        self.assertEqual(len(session.calls), 1)
        url, request = session.calls[0]
        self.assertEqual(url, "https://api.deepseek.com/chat/completions")
        self.assertEqual(request["headers"]["Authorization"], "Bearer key")
        payload = request["json"]
        self.assertEqual(payload["response_format"], {"type": "json_object"})
        self.assertEqual(payload["max_tokens"], 400)
        self.assertEqual(payload["thinking"], {"type": "disabled"})
        self.assertIn("先思考、再回答", payload["messages"][0]["content"])
        self.assertEqual(
            payload["messages"][-2:],
            [history[0], {"role": "user", "content": "现在的话"}],
        )

    async def test_empty_content_falls_back_per_request_only(self):
        session = FakeSession(
            empty_response(),
            ok_response("在的"),
            ok_response('{"send":true,"message":"还在"}'),
        )
        chat = DeepSeekChat(settings())
        chat._session = session

        first = await chat.respond("在吗", [])
        self.assertEqual(first, Decision(True, "在的"))
        self.assertIn("response_format", session.calls[0][1]["json"])
        self.assertNotIn("response_format", session.calls[1][1]["json"])

        # 下一条消息重新使用 JSON 模式，不会永久退化成纯文本
        second = await chat.respond("还在吗", [])
        self.assertEqual(second, Decision(True, "还在"))
        self.assertIn("response_format", session.calls[2][1]["json"])

    async def test_empty_content_raises_when_retry_also_empty(self):
        session = FakeSession(empty_response(), empty_response())
        chat = DeepSeekChat(settings())
        chat._session = session

        with self.assertRaisesRegex(RuntimeError, "空内容"):
            await chat.respond("在吗", [])

    async def test_unsupported_thinking_param_falls_back(self):
        bad = FakeResponse(status=400, body='{"error":{"message":"unknown parameter: thinking"}}')
        session = FakeSession(bad, ok_response(), ok_response())
        chat = DeepSeekChat(settings())
        chat._session = session

        first = await chat.respond("在吗", [])
        self.assertEqual(first.message, "嗯")
        self.assertIn("thinking", session.calls[0][1]["json"])
        self.assertNotIn("thinking", session.calls[1][1]["json"])

        second = await chat.respond("还在吗", [])
        self.assertEqual(second.message, "嗯")
        self.assertNotIn("thinking", session.calls[2][1]["json"])

    async def test_transient_error_is_retried(self):
        failure = FakeResponse(status=503, body='{"error":"busy"}')
        session = FakeSession(failure, ok_response())
        chat = DeepSeekChat(settings())
        chat._session = session

        with patch("app.asyncio.sleep", new=AsyncMock()):
            decision = await chat.respond("在吗", [])

        self.assertEqual(decision.message, "嗯")
        self.assertEqual(len(session.calls), 2)

    async def test_auth_error_is_not_retried(self):
        failure = FakeResponse(status=401, body='{"error":"invalid key"}')
        session = FakeSession(failure)
        chat = DeepSeekChat(settings())
        chat._session = session

        with self.assertRaisesRegex(RuntimeError, "HTTP 401"):
            await chat.respond("在吗", [])
        self.assertEqual(len(session.calls), 1)

    async def test_ambient_prompt_differs(self):
        session = FakeSession(
            ok_response('{"send":false,"message":""}'),
            ok_response('{"send":true,"message":"在的"}'),
        )
        chat = DeepSeekChat(settings())
        chat._session = session
        await chat.respond("随便聊聊", [], direct=False)
        ambient_prompt = session.calls[0][1]["json"]["messages"][0]["content"]
        self.assertIn("可能不是在对你说话", ambient_prompt)

        await chat.respond("在吗", [], direct=True)
        direct_prompt = session.calls[1][1]["json"]["messages"][0]["content"]
        self.assertNotIn("可能不是在对你说话", direct_prompt)

    async def test_bot_reply_silence_history_and_deduplication(self):
        bot = AyaneBot(settings(group_ambient_reply=True))
        bot.ai = FakeAI(Decision(False, ""), Decision(True, "嗯，我在。"))
        ignored = FakeMessage("1", "广告")
        replied = FakeMessage("2", "你好")

        await bot._handle(ignored, "c2c:user", "私聊", direct=False)
        await bot._handle(replied, "c2c:user", "私聊")
        await bot._handle(replied, "c2c:user", "私聊")

        self.assertEqual(ignored.replies, [])
        self.assertEqual(replied.replies, [{"content": "嗯，我在。"}])
        self.assertEqual(len(bot.ai.calls), 2)
        self.assertEqual(len(bot.history.get("c2c:user")), 2)
        await bot.close()

    async def test_direct_message_retries_when_model_refuses(self):
        bot = AyaneBot(settings())
        bot.ai = FakeAI(Decision(False, "", "看起来不是在找我"), Decision(True, "在的"))
        message = FakeMessage("1", "在吗")

        await bot._handle(message, "c2c:user", "私聊", direct=True)

        self.assertEqual(message.replies, [{"content": "在的"}])
        self.assertEqual(len(bot.ai.calls), 2)
        await bot.close()

    async def test_ambient_group_message_skipped_without_ai_call(self):
        bot = AyaneBot(settings(group_ambient_reply=False))
        bot.ai = FakeAI()
        message = FakeGroupMessage("1", "今天好热")

        await bot._handle(message, bot._group_key(message), "群消息", direct=False)

        self.assertEqual(message.replies, [])
        self.assertEqual(bot.ai.calls, [])
        await bot.close()

    async def test_ambient_group_message_proactive_with_cooldown(self):
        bot = AyaneBot(settings(ambient_cooldown=60))
        bot.ai = FakeAI(Decision(True, "今天确实好热"), Decision(True, "嗯？"))
        first = FakeGroupMessage("1", "今天好热")
        second = FakeGroupMessage("2", "你们吃了吗")
        too_short = FakeGroupMessage("3", "嗯")

        await bot._handle(first, bot._group_key(first), "群消息", direct=False)
        await bot._handle(second, bot._group_key(second), "群消息", direct=False)
        await bot._handle(too_short, bot._group_key(too_short), "群消息", direct=False)

        self.assertEqual(first.replies, [{"content": "今天确实好热"}])
        self.assertEqual(second.replies, [])
        self.assertEqual(too_short.replies, [])
        self.assertEqual(len(bot.ai.calls), 1)
        await bot.close()

    async def test_mentioned_group_message_replies(self):
        bot = AyaneBot(settings())
        bot.ai = FakeAI(Decision(True, "在的，怎么啦？"))
        message = FakeGroupMessage("1", "<@!42> 在吗")

        await bot._handle(
            message,
            bot._group_key(message),
            "群消息",
            direct=True,
            speaker=member_label("u1"),
        )

        self.assertEqual(message.replies, [{"content": "在的，怎么啦？"}])
        self.assertEqual(bot.ai.calls[0][0], "成员u1：在吗")
        self.assertTrue(bot.ai.calls[0][2])
        self.assertEqual(len(bot.history.get("group:g1")), 2)
        await bot.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
