import json
import os
import re
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from botpy.connection import ConnectionState

from app import (
    AIChat,
    AyaneBot,
    Decision,
    GroupMessageEvent,
    MemoryStore,
    Settings,
    TelegramBot,
    called_by_name,
    clean_message,
    member_label,
    parse_decision,
    telegram_display_name,
)


def settings(**overrides):
    values = {
        "qq_appid": "appid",
        "qq_secret": "secret",
        "api_key": "key",
        "memory_file": os.path.join(
            tempfile.gettempdir(), f"ayane-test-{uuid.uuid4().hex}.json"
        ),
    }
    values.update(overrides)
    return Settings(**values)


TIME_PREFIX = re.compile(r"^\[\d{4}-\d{2}-\d{2} \d{2}:\d{2}\] ")


def strip_times(lines):
    return [TIME_PREFIX.sub("", line) for line in lines]


def make_chat(**overrides):
    cfg = settings(**overrides)
    memory = MemoryStore(
        cfg.memory_file,
        cfg.history_turns,
        summary_max_chars=cfg.summary_max_chars,
        summary_batch_chars=cfg.summary_batch_chars,
        summary_enabled=cfg.summary_enabled,
        persona_file=cfg.persona_file,
        persona_prompt=cfg.persona_prompt,
        bot_name=cfg.bot_name,
        timezone=cfg.timezone,
    )
    return AIChat(cfg, memory), memory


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
    def __init__(self, *decisions, summary="旧对话摘要"):
        self.decisions = list(decisions)
        self.calls = []
        self.summary = summary
        self.summary_calls = []

    async def respond(self, content, conversation_key, direct=True, must_reply=False):
        self.calls.append((content, conversation_key, direct))
        return self.decisions.pop(0)

    async def summarize(self, old_summary, lines):
        self.summary_calls.append((old_summary, list(lines)))
        return self.summary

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

    async def close(self):
        self.closed = True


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
        self.assertEqual(
            parse_decision('{"send":true,"message":"好","remember":"他叫小明"}'),
            Decision(True, "好", "", "他叫小明"),
        )
        self.assertEqual(
            parse_decision(
                '{"send":true,"message":"好","forget":["旧事","旧事"," "]}'
            ),
            Decision(True, "好", "", "", ("旧事",)),
        )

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
        self.assertEqual(loaded.api_key, "custom")
        self.assertEqual(loaded.api_base_url, "https://api.deepseek.com")
        self.assertEqual(loaded.api_model, "deepseek-flash")

        env.update(
            {
                "API_BASE_URL": "https://example.com/v1/",
                "API_MODEL": "qwen-plus",
            }
        )
        with patch.dict("os.environ", env, clear=True):
            custom = Settings.from_env()
        self.assertEqual(custom.api_base_url, "https://example.com/v1")
        self.assertEqual(custom.api_model, "qwen-plus")

    def test_clean_message(self):
        self.assertEqual(clean_message(" <@!123>  你好 ", 20), "你好")
        self.assertEqual(clean_message("abcdef", 3), "abc")
        self.assertEqual(clean_message(None, 3), "")

    def test_memory_file_records_persona_format_and_context(self):
        path = os.path.join(tempfile.gettempdir(), f"ayane-mem-{uuid.uuid4().hex}.json")
        memory = MemoryStore(path, history_turns=2)
        self.assertTrue(os.path.exists(path))
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        self.assertIn("AI聊天助手", raw["persona"])
        self.assertIn("JSON", raw["format"])

        for index in range(3):
            memory.append_exchange("c2c:u1", f"u{index}", f"a{index}", f"记{index}")

        reloaded = MemoryStore(path, history_turns=2)
        data = reloaded.read()
        self.assertEqual(
            strip_times(data["contexts"]["c2c:u1"]),
            ["u1", "Ayane：a1", "u2", "Ayane：a2"],
        )
        self.assertRegex(
            data["contexts"]["c2c:u1"][0], r"^\[\d{4}-\d{2}-\d{2} \d{2}:\d{2}\] "
        )
        self.assertEqual(len(data["important"]), 3)
        prompt = reloaded.render("c2c:u1")
        self.assertIn("【当前时间】", prompt)
        self.assertIn("时间戳", prompt)
        self.assertIn("不要凭记忆猜测或编造时间", prompt)
        self.assertIn("u2", prompt)
        self.assertIn("Ayane：a2", prompt)
        self.assertIn("记1", prompt)
        self.assertIn("JSON", prompt)
        # 被挤出上下文的旧对话进入待压缩队列
        self.assertEqual(strip_times(data["pending"]["c2c:u1"]), ["u0", "Ayane：a0"])

    def test_memory_forget_removes_only_existing_important(self):
        path = os.path.join(tempfile.gettempdir(), f"ayane-mem-{uuid.uuid4().hex}.json")
        memory = MemoryStore(path, history_turns=2)
        memory.append_exchange("chat", "u1", "a1", "对方喜欢蓝色")
        memory.append_exchange("chat", "u2", "a2", "对方叫小明")
        memory.append_exchange(
            "chat",
            "u3",
            "a3",
            "对方现在喜欢绿色",
            forget=("对方喜欢蓝色", "不存在的条目"),
        )
        self.assertEqual(
            memory.read()["important"],
            ["对方叫小明", "对方现在喜欢绿色"],
        )

    def test_memory_pending_summary_lifecycle(self):
        path = os.path.join(tempfile.gettempdir(), f"ayane-mem-{uuid.uuid4().hex}.json")
        memory = MemoryStore(
            path,
            history_turns=2,
            summary_max_chars=120,
            summary_batch_chars=10,
        )
        for index in range(3):
            memory.append_exchange("chat", f"u{index}", f"a{index}")

        old_summary, pending = memory.prepare_summary("chat")
        self.assertEqual(old_summary, "")
        self.assertEqual(strip_times(pending), ["u0", "Ayane：a0"])
        self.assertEqual(memory.render("chat").count("更早对话的摘要"), 0)

        memory.apply_summary("chat", "用户和 Ayane 聊了 u0/a0，约好继续画画。")
        data = memory.read()
        self.assertEqual(data["pending"], {})
        self.assertEqual(
            data["summaries"]["chat"], "用户和 Ayane 聊了 u0/a0，约好继续画画。"
        )
        self.assertEqual(memory.prepare_summary("chat"), ("", []))

        reloaded = MemoryStore(
            path,
            history_turns=2,
            summary_max_chars=120,
            summary_batch_chars=10,
        )
        prompt = reloaded.render("chat")
        self.assertIn("更早对话的摘要", prompt)
        self.assertIn("继续画画", prompt)
        # 摘要过长会被限制在 summary_max_chars 内，并尽量在句子边界结束
        reloaded.apply_summary("chat", "长" * 500)
        self.assertEqual(len(reloaded.read()["summaries"]["chat"]), 120)
        reloaded.apply_summary("chat", "甲" * 100 + "。" + "乙" * 100)
        self.assertEqual(
            reloaded.read()["summaries"]["chat"], "甲" * 100 + "。"
        )

    def test_memory_summary_switch_off_drops_pending(self):
        path = os.path.join(tempfile.gettempdir(), f"ayane-mem-{uuid.uuid4().hex}.json")
        memory = MemoryStore(path, history_turns=1, summary_batch_chars=10)
        for index in range(3):
            memory.append_exchange("chat", f"u{index}", f"a{index}")
        self.assertTrue(memory.read()["pending"]["chat"])

        disabled = MemoryStore(
            path,
            history_turns=1,
            summary_batch_chars=10,
            summary_enabled=False,
        )
        data = disabled.read()
        self.assertEqual(data["pending"], {})
        self.assertEqual(disabled.prepare_summary("chat"), ("", []))
        disabled.append_exchange("chat", "u3", "a3")
        self.assertEqual(disabled.read()["pending"], {})

    def test_memory_can_disable_context(self):
        path = os.path.join(tempfile.gettempdir(), f"ayane-mem-{uuid.uuid4().hex}.json")
        memory = MemoryStore(path, history_turns=0)
        memory.append_exchange("chat", "u", "a", "重要")
        memory = MemoryStore(path, history_turns=0)
        self.assertEqual(memory.read()["contexts"], {})
        self.assertEqual(memory.read()["important"], ["重要"])

    def test_memory_reads_latest_file_content(self):
        path = os.path.join(tempfile.gettempdir(), f"ayane-mem-{uuid.uuid4().hex}.json")
        memory = MemoryStore(path, history_turns=4)
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        payload["important"] = ["手改的重要记忆"]
        Path(path).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        self.assertIn("手改的重要记忆", memory.render("chat"))

    def test_settings_validation(self):
        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaisesRegex(ValueError, "QQ_APPID"):
                Settings.from_env()
        env = {
            "QQ_APPID": "id",
            "QQ_SECRET": "secret",
            "API_KEY": "key",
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
        env = {"QQ_APPID": "id", "QQ_SECRET": "s", "API_KEY": "k"}
        with patch.dict("os.environ", env, clear=True):
            loaded = Settings.from_env()
        self.assertTrue(loaded.group_ambient_reply)
        self.assertEqual(loaded.history_turns, 8)
        self.assertEqual(loaded.max_input_chars, 500)
        self.assertEqual(loaded.ambient_cooldown, 15)
        self.assertEqual(loaded.memory_file, "data/memory.json")
        self.assertEqual(loaded.summary_max_chars, 800)
        self.assertEqual(loaded.summary_batch_chars, 300)
        self.assertTrue(loaded.summary_enabled)

        legacy = {"QQ_APPID": "id", "QQ_SECRET": "s", "DEEPSEEK_API_KEY": "k"}
        with patch.dict("os.environ", legacy, clear=True):
            with self.assertRaisesRegex(ValueError, "API_KEY"):
                Settings.from_env()

    def test_telegram_only_settings(self):
        env = {"TELEGRAM_BOT_TOKEN": "tg-token", "API_KEY": "key"}
        with patch.dict("os.environ", env, clear=True):
            loaded = Settings.from_env()
        self.assertEqual(loaded.telegram_token, "tg-token")
        self.assertEqual(loaded.telegram_api_base, "https://api.telegram.org")
        self.assertEqual(loaded.qq_appid, "")
        self.assertEqual(loaded.qq_secret, "")

        env = {
            "TELEGRAM_TOKEN": "alias-token",
            "API_KEY": "key",
            "TELEGRAM_API_BASE": "https://tg.example.com/bot/",
        }
        with patch.dict("os.environ", env, clear=True):
            alias = Settings.from_env()
        self.assertEqual(alias.telegram_token, "alias-token")
        self.assertEqual(alias.telegram_api_base, "https://tg.example.com/bot")

        env = {"QQ_APPID": "only-id", "API_KEY": "key"}
        with patch.dict("os.environ", env, clear=True):
            with self.assertRaisesRegex(ValueError, "同时填写"):
                Settings.from_env()

    def test_called_by_name_and_telegram_display_name(self):
        self.assertTrue(called_by_name("Ayane 在吗"))
        self.assertTrue(called_by_name("绫音在吗"))
        self.assertFalse(called_by_name("今天好热"))
        self.assertTrue(called_by_name("小助在吗", ("小助手", "小助")))
        self.assertFalse(called_by_name("Ayane 在吗", ("小助手",)))
        self.assertEqual(
            telegram_display_name({"first_name": "小", "last_name": "明"}), "小 明"
        )
        self.assertEqual(telegram_display_name({"username": "ming"}), "@ming")
        self.assertEqual(telegram_display_name({"id": 1234567}), "tg4567")
        self.assertEqual(telegram_display_name({}), "TG成员")

    def test_persona_file_reads_live_and_falls_back(self):
        mem_path = os.path.join(tempfile.gettempdir(), f"ayane-mem-{uuid.uuid4().hex}.json")
        persona_path = os.path.join(
            tempfile.gettempdir(), f"ayane-persona-{uuid.uuid4().hex}.txt"
        )
        memory = MemoryStore(mem_path, history_turns=2, persona_file=persona_path)
        self.assertIn("AI聊天助手", memory.render("chat"))

        Path(persona_path).write_text("你是一个测试人设。", encoding="utf-8")
        self.assertIn("你是一个测试人设。", memory.render("chat"))

        reloaded = MemoryStore(mem_path, history_turns=2, persona_file=persona_path)
        self.assertIn("你是一个测试人设。", reloaded.render("chat"))

        Path(persona_path).write_text("  \n", encoding="utf-8")
        self.assertIn("AI聊天助手", memory.render("chat"))

        overridden = MemoryStore(
            mem_path,
            history_turns=2,
            persona_file=persona_path,
            persona_prompt="环境变量里的人设",
        )
        self.assertIn("环境变量里的人设", overridden.render("chat"))

    def test_persona_and_bot_settings(self):
        env = {
            "QQ_APPID": "id",
            "QQ_SECRET": "s",
            "API_KEY": "k",
            "PERSONA_FILE": "data/persona.txt",
            "PERSONA_PROMPT": "自定义人设",
            "BOT_NAME": "小助手",
            "BOT_ALIASES": "小助手，小助",
            "TIMEZONE": "UTC",
        }
        with patch.dict("os.environ", env, clear=True):
            loaded = Settings.from_env()
        self.assertEqual(loaded.persona_file, "data/persona.txt")
        self.assertEqual(loaded.persona_prompt, "自定义人设")
        self.assertEqual(loaded.bot_name, "小助手")
        self.assertEqual(loaded.bot_aliases, ("小助手", "小助"))
        self.assertEqual(loaded.timezone, "UTC")

        with patch.dict(
            "os.environ",
            {"QQ_APPID": "id", "QQ_SECRET": "s", "API_KEY": "k"},
            clear=True,
        ):
            default = Settings.from_env()
        self.assertEqual(default.persona_file, "")
        self.assertEqual(default.bot_name, "Ayane")
        self.assertEqual(default.bot_aliases, ("Ayane", "绫音"))
        self.assertEqual(default.timezone, "Asia/Shanghai")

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

    async def test_ai_single_request(self):
        session = FakeSession(ok_response('{"send":true,"message":"这是什么颜色？"}'))
        chat, memory = make_chat()
        memory.append_exchange("chat", "之前的话", "之前的话")
        chat._session = session
        decision = await chat.respond("现在的话", "chat")
        self.assertEqual(decision, Decision(True, "这是什么颜色？"))
        self.assertEqual(len(session.calls), 1)
        url, request = session.calls[0]
        self.assertEqual(url, "https://api.deepseek.com/chat/completions")
        self.assertEqual(request["headers"]["Authorization"], "Bearer key")
        payload = request["json"]
        self.assertEqual(payload["response_format"], {"type": "json_object"})
        self.assertEqual(payload["max_tokens"], 400)
        self.assertEqual(payload["thinking"], {"type": "disabled"})
        system_prompt = payload["messages"][0]["content"]
        self.assertIn("先思考、再回答", system_prompt)
        self.assertIn("Ayane", system_prompt)
        self.assertIn("之前的话", system_prompt)
        self.assertEqual(
            payload["messages"][1], {"role": "user", "content": "现在的话"}
        )
        self.assertEqual(len(payload["messages"]), 2)

    async def test_empty_content_falls_back_per_request_only(self):
        session = FakeSession(
            empty_response(),
            ok_response("在的"),
            ok_response('{"send":true,"message":"还在"}'),
        )
        chat, _ = make_chat()
        chat._session = session

        first = await chat.respond("在吗", "chat")
        self.assertEqual(first, Decision(True, "在的"))
        self.assertIn("response_format", session.calls[0][1]["json"])
        self.assertNotIn("response_format", session.calls[1][1]["json"])

        # 下一条消息重新使用 JSON 模式，不会永久退化成纯文本
        second = await chat.respond("还在吗", "chat")
        self.assertEqual(second, Decision(True, "还在"))
        self.assertIn("response_format", session.calls[2][1]["json"])

    async def test_empty_content_raises_when_retry_also_empty(self):
        session = FakeSession(empty_response(), empty_response())
        chat, _ = make_chat()
        chat._session = session

        with self.assertRaisesRegex(RuntimeError, "空内容"):
            await chat.respond("在吗", "chat")

    async def test_unsupported_thinking_param_falls_back(self):
        bad = FakeResponse(status=400, body='{"error":{"message":"unknown parameter: thinking"}}')
        session = FakeSession(bad, ok_response(), ok_response())
        chat, _ = make_chat()
        chat._session = session

        first = await chat.respond("在吗", "chat")
        self.assertEqual(first.message, "嗯")
        self.assertIn("thinking", session.calls[0][1]["json"])
        self.assertNotIn("thinking", session.calls[1][1]["json"])

        second = await chat.respond("还在吗", "chat")
        self.assertEqual(second.message, "嗯")
        self.assertNotIn("thinking", session.calls[2][1]["json"])

    async def test_transient_error_is_retried(self):
        failure = FakeResponse(status=503, body='{"error":"busy"}')
        session = FakeSession(failure, ok_response())
        chat, _ = make_chat()
        chat._session = session

        with patch("app.asyncio.sleep", new=AsyncMock()):
            decision = await chat.respond("在吗", "chat")

        self.assertEqual(decision.message, "嗯")
        self.assertEqual(len(session.calls), 2)

    async def test_auth_error_is_not_retried(self):
        failure = FakeResponse(status=401, body='{"error":"invalid key"}')
        session = FakeSession(failure)
        chat, _ = make_chat()
        chat._session = session

        with self.assertRaisesRegex(RuntimeError, "HTTP 401"):
            await chat.respond("在吗", "chat")
        self.assertEqual(len(session.calls), 1)

    async def test_custom_bot_name_in_prompt_and_memory(self):
        session = FakeSession(ok_response('{"send":false,"message":""}'))
        chat, memory = make_chat(
            bot_name="小助手",
            bot_aliases=("小助手", "助手酱"),
            persona_prompt="你是小助手。",
        )
        chat._session = session
        await chat.respond("随便聊聊", "chat", direct=False)
        prompt = session.calls[0][1]["json"]["messages"][0]["content"]
        self.assertIn("你是小助手。", prompt)
        self.assertIn("小助手／助手酱", prompt)
        self.assertNotIn("Ayane／绫音", prompt)

        memory.append_exchange("chat", "你好", "在的", "重要信息")
        self.assertEqual(
            strip_times(memory.read()["contexts"]["chat"]),
            ["你好", "小助手：在的"],
        )
        self.assertIn("【小助手 认为重要的事】", memory.render("chat"))

        bot = AyaneBot(
            settings(bot_name="小助手", bot_aliases=("小助手", "助手酱"))
        )
        self.assertTrue(bot._called_by_name("助手酱在吗"))
        self.assertFalse(bot._called_by_name("Ayane 在吗"))
        await bot.close()

    async def test_ai_summarize_request(self):
        session = FakeSession(
            ok_response("用户之前聊过画画，喜欢蓝色。")
        )
        chat, _ = make_chat(summary_max_chars=200)
        chat._session = session
        summary = await chat.summarize("旧摘要内容", ["小明：我喜欢蓝色", "Ayane：蓝色好看"])
        self.assertEqual(summary, "用户之前聊过画画，喜欢蓝色。")
        url, request = session.calls[0]
        self.assertEqual(url, "https://api.deepseek.com/chat/completions")
        payload = request["json"]
        self.assertNotIn("response_format", payload)
        self.assertEqual(payload["model"], "deepseek-flash")
        system_prompt = payload["messages"][0]["content"]
        self.assertIn("记忆", system_prompt)
        self.assertIn("时间信息", system_prompt)
        self.assertIn("200", system_prompt)
        user_content = payload["messages"][1]["content"]
        self.assertIn("旧摘要内容", user_content)
        self.assertIn("小明：我喜欢蓝色", user_content)

    async def test_ai_summarize_recompresses_when_too_long(self):
        session = FakeSession(
            ok_response("长" * 100 + "。"),
            ok_response("简短摘要。"),
        )
        chat, _ = make_chat(summary_max_chars=20)
        chat._session = session
        summary = await chat.summarize("旧摘要", ["新对话"])
        self.assertEqual(summary, "简短摘要。")
        self.assertEqual(len(session.calls), 2)
        second_prompt = session.calls[1][1]["json"]["messages"][0]["content"]
        self.assertIn("压缩到20字以内", second_prompt)

    async def test_engine_summarizes_overflow_into_memory(self):
        bot = AyaneBot(
            settings(
                history_turns=1,
                summary_max_chars=100,
                summary_batch_chars=10,
            )
        )
        fake_ai = FakeAI(
            Decision(True, "第一句回复"),
            Decision(True, "第二句回复"),
            summary="用户和 Ayane 互相打了招呼。",
        )
        bot.ai = fake_ai
        await bot._handle(FakeMessage("1", "你好呀"), "c2c:user", "私聊")
        await bot._handle(FakeMessage("2", "今天画画了吗"), "c2c:user", "私聊")

        self.assertEqual(len(fake_ai.summary_calls), 1)
        old_summary, pending = fake_ai.summary_calls[0]
        self.assertEqual(old_summary, "")
        self.assertEqual(strip_times(pending), ["你好呀", "Ayane：第一句回复"])
        data = bot.memory.read()
        self.assertEqual(data["summaries"]["c2c:user"], "用户和 Ayane 互相打了招呼。")
        self.assertEqual(data["pending"], {})
        prompt = bot.memory.render("c2c:user")
        self.assertIn("更早对话的摘要", prompt)
        self.assertIn("互相打了招呼", prompt)
        await bot.close()

    async def test_summary_switch_off_skips_compression(self):
        bot = AyaneBot(
            settings(
                history_turns=1,
                summary_max_chars=100,
                summary_batch_chars=10,
                summary_enabled=False,
            )
        )
        fake_ai = FakeAI(Decision(True, "第一句"), Decision(True, "第二句"))
        bot.ai = fake_ai

        await bot._handle(FakeMessage("1", "你好呀"), "c2c:user", "私聊")
        await bot._handle(FakeMessage("2", "今天画画了吗"), "c2c:user", "私聊")

        self.assertEqual(fake_ai.summary_calls, [])
        data = bot.memory.read()
        self.assertEqual(data["pending"], {})
        self.assertEqual(data["summaries"], {})
        self.assertEqual(
            strip_times(data["contexts"]["c2c:user"]),
            ["今天画画了吗", "Ayane：第二句"],
        )
        await bot.close()

    async def test_ambient_prompt_differs(self):
        session = FakeSession(
            ok_response('{"send":false,"message":""}'),
            ok_response('{"send":true,"message":"在的"}'),
        )
        chat, _ = make_chat()
        chat._session = session
        await chat.respond("随便聊聊", "chat", direct=False)
        ambient_prompt = session.calls[0][1]["json"]["messages"][0]["content"]
        self.assertIn("可能不是在对你说话", ambient_prompt)

        await chat.respond("在吗", "chat", direct=True)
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
        context = bot.memory.read()["contexts"]["c2c:user"]
        self.assertEqual(
            strip_times(context), ["广告", "你好", "Ayane：嗯，我在。"]
        )
        await bot.close()

    async def test_bot_records_remember_into_memory(self):
        bot = AyaneBot(settings())
        bot.ai = FakeAI(
            Decision(True, "记下了，你叫小明。", "对方介绍了自己", "对方叫小明，喜欢蓝色")
        )
        message = FakeMessage("1", "我叫小明，喜欢蓝色")

        await bot._handle(message, "c2c:user", "私聊")

        self.assertEqual(bot.memory.read()["important"], ["对方叫小明，喜欢蓝色"])
        await bot.close()

    async def test_bot_records_forget_from_model(self):
        bot = AyaneBot(settings())
        bot.memory.append_exchange("chat", "旧消息", "旧回复", "对方喜欢蓝色")
        bot.ai = FakeAI(
            Decision(
                True,
                "记住了，绿色也很好看。",
                "",
                "对方现在喜欢绿色",
                ("对方喜欢蓝色",),
            )
        )

        await bot._handle(FakeMessage("1", "我现在喜欢绿色"), "chat", "私聊")

        self.assertEqual(bot.memory.read()["important"], ["对方现在喜欢绿色"])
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
        self.assertEqual(
            strip_times(bot.memory.read()["contexts"]["group:g1"]),
            ["成员u1：在吗", "Ayane：在的，怎么啦？"],
        )
        await bot.close()

    async def test_telegram_private_message_replies_and_records_memory(self):
        bot = TelegramBot(settings(telegram_token="tg-token"))
        bot.ai = FakeAI(Decision(True, "在的"))
        bot._session = FakeSession(FakeResponse({"ok": True, "result": {"message_id": 9}}))

        await bot._on_message(
            {
                "message_id": 5,
                "chat": {"id": 123, "type": "private"},
                "from": {"id": 77, "is_bot": False, "first_name": "小明"},
                "text": "在吗",
            }
        )

        self.assertEqual(bot.ai.calls, [("在吗", "telegram:123", True)])
        url, request = bot._session.calls[0]
        self.assertEqual(url, "https://api.telegram.org/bottg-token/sendMessage")
        self.assertEqual(
            request["json"],
            {
                "chat_id": 123,
                "text": "在的",
                "reply_to_message_id": 5,
                "allow_sending_without_reply": True,
            },
        )
        self.assertEqual(
            strip_times(bot.memory.read()["contexts"]["telegram:123"]),
            ["在吗", "Ayane：在的"],
        )
        await bot.close()

    async def test_telegram_group_mention_and_ambient_skip(self):
        bot = TelegramBot(
            settings(telegram_token="tg-token", group_ambient_reply=False)
        )
        bot.username = "ayane_bot"
        bot.bot_id = 42
        bot.ai = FakeAI(Decision(True, "在的，怎么啦？"))
        bot._session = FakeSession(FakeResponse({"ok": True, "result": {}}))

        await bot._on_message(
            {
                "message_id": 1,
                "chat": {"id": -100, "type": "supergroup"},
                "from": {"id": 7, "is_bot": False, "first_name": "小明"},
                "text": "@ayane_bot 在吗",
                "entities": [{"type": "mention", "offset": 0, "length": 10}],
            }
        )
        await bot._on_message(
            {
                "message_id": 2,
                "chat": {"id": -100, "type": "supergroup"},
                "from": {"id": 7, "is_bot": False, "first_name": "小明"},
                "text": "今天好热",
            }
        )

        self.assertEqual(bot.ai.calls, [("小明：在吗", "telegram:-100", True)])
        self.assertEqual(
            strip_times(bot.memory.read()["contexts"]["telegram:-100"]),
            ["小明：在吗", "Ayane：在的，怎么啦？"],
        )
        await bot.close()

    async def test_telegram_mention_detection(self):
        bot = TelegramBot(settings(telegram_token="tg-token"))
        bot.username = "ayane_bot"
        bot.bot_id = 42

        self.assertTrue(
            bot._mentioned_bot(
                {"entities": [{"type": "text_mention", "user": {"id": 42}}]}, "hi"
            )
        )
        self.assertTrue(
            bot._mentioned_bot({"entities": []}, "hey @AYANE_BOT hello")
        )
        self.assertFalse(bot._mentioned_bot({"entities": []}, "hello"))
        self.assertTrue(bot._is_reply_to_bot({"id": 42, "is_bot": True}))
        self.assertTrue(
            bot._is_reply_to_bot({"username": "ayane_bot", "is_bot": True})
        )
        self.assertFalse(bot._is_reply_to_bot({"id": 7, "is_bot": False}))
        self.assertEqual(bot._strip_bot_mention("@ayane_bot"), "@ayane_bot")
        self.assertEqual(bot._strip_bot_mention("@ayane_bot 你好"), "你好")
        await bot.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
