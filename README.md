# Ayane Chat Bot

一个 AI 模型驱动的聊天机器人，默认采用 Ayane（绫音）人设：戴眼镜、好奇心旺盛、话不多的高二女生。

支持 QQ 开放平台与 Telegram Bot，两者可以单独启用，也可以同时运行。收到消息后由 AI 模型自己判断要不要回复，不回复时不产生任何消息。

默认使用 DeepSeek 官方 API（`deepseek-flash`），也可以通过环境变量接入任意 OpenAI 兼容平台，不绑定单一模型。

## 特性

- QQ：群聊 @、群聊全量消息、C2C 私聊、频道 @、频道私信
- Telegram：私聊、群聊 @ / 回复机器人 / 叫名字，长轮询接入，无需公网端口或 Webhook
- AI 模型驱动，支持任意 OpenAI 兼容的 Chat Completions 平台，留空则使用 DeepSeek 官方
- 单次请求同时完成「是否回复」判断与「回复内容」生成，token 消耗低
- 群聊消息自动带上发言人昵称，上下文按会话共享，接近真人群聊的阅读体验
- 支持自定义人设与 Bot 名称/别名：无人设时默认使用通用 AI 聊天助手人设，仓库在 `data/persona.txt` 提供 Ayane 示例
- 消息带时间：系统提示包含当前时间，聊天记录每行带时间戳，格式规则要求模型以时间和时间戳为准，不凭记忆猜测
- 单文件记忆 `data/memory.json`：人设、JSON 格式、各会话近期上下文、压缩摘要和 Bot 认为重要的事，回复前重新读取
- 伪无限上下文：超出 `HISTORY_TURNS` 被挤出的旧对话由 AI 总结压缩进记忆文件，随着对话不断合并更新
- AI 可自行忘却：通过 `forget` 字段删除过时/矛盾的重要事项；摘要超长时会二次压缩并在句子边界收尾
- 消息去重、主动发言冷却、异常自动重连
- 非 root 运行、无对外端口、仅需出站连接

## 快速开始

### 1. 准备凭据

至少选择一种聊天平台：

- QQ 开放平台（https://q.qq.com）创建机器人，获取 `AppID` 与 `AppSecret`
- Telegram：向 [@BotFather](https://t.me/BotFather) 发送 `/newbot` 获取 Bot Token

以及 AI 模型凭据：

- DeepSeek 开放平台（https://platform.deepseek.com）创建 API Key，或任意 OpenAI 兼容平台的 Key / 地址 / 模型名

### 2. 配置

```bash
cp .env.example .env
```

编辑 `.env`，例如只用 Telegram：

```env
TELEGRAM_BOT_TOKEN=123456:ABC...
API_KEY=sk-xxx
```

或使用 QQ：

```env
QQ_APPID=你的AppID
QQ_SECRET=你的AppSecret
API_KEY=sk-xxx
```

两套凭据都填写时会同时启动 QQ 和 Telegram，共用同一个记忆文件。

### 3. 启动

Docker Compose（推荐使用 GHCR 预构建镜像）：

```bash
docker compose pull
docker compose up -d
docker compose logs -f ayane
```

本地修改代码后重新构建：

```bash
docker compose up -d --build
docker compose logs -f ayane
```

直接使用 Docker（GHCR 镜像支持 `linux/amd64` 与 `linux/arm64`）：

```bash
docker pull ghcr.io/pzwboy/ayane-chat-bot:v1.3.2

docker run -d \
  --name ayane \
  --env-file .env \
  -v ayane-data:/app/data \
  --restart unless-stopped \
  ghcr.io/pzwboy/ayane-chat-bot:v1.3.2
```

镜像同时提供 `latest` 标签；生产环境建议固定版本号。

无法访问 GHCR 或需要离线安装时，可下载 Release 里的离线镜像包：

```bash
curl -LO https://github.com/pzwboy/ayane-chat-bot/releases/download/v1.3.2/ayane-chat-bot-v1.3.2.tar.gz
docker load -i ayane-chat-bot-v1.3.2.tar.gz

docker run -d \
  --name ayane \
  --env-file .env \
  -v ayane-data:/app/data \
  --restart unless-stopped \
  ayane-chat-bot:v1.3.2
```

`-v ayane-data:/app/data` 用于持久化记忆文件，删除重建容器后上下文、摘要和重要事项不会丢失。

本地运行：

```bash
pip install -r requirements.txt
python app.py
```

## 环境变量

| 变量 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `QQ_APPID` | 二选一 | - | QQ 机器人 AppID，填写后 `QQ_SECRET` 也要同时填写 |
| `QQ_SECRET` | 二选一 | - | QQ 机器人 AppSecret |
| `TELEGRAM_BOT_TOKEN` | 二选一 | - | Telegram Bot Token，也兼容 `TELEGRAM_TOKEN` |
| `TELEGRAM_API_BASE` | 否 | `https://api.telegram.org` | Telegram Bot API 地址，自建 API 服务器时可修改 |
| `API_KEY` | 是 | - | AI 平台 API Key |
| `API_BASE_URL` | 否 | `https://api.deepseek.com` | OpenAI 兼容平台地址，自动拼接 `/chat/completions` |
| `API_MODEL` | 否 | `deepseek-flash` | 模型名称 |
| `AI_THINKING` | 否 | `disabled` | 模型原生 thinking 开关；`enabled` 时思考 token 会与正文共用额度，容易导致空回复 |
| `AI_DECIDE_REPLY` | 否 | `true` | 是否让模型决定回不回；`false` 则必回 |
| `GROUP_AMBIENT_REPLY` | 否 | `true` | 群内未点名时是否交给模型判断并主动接话；`false` 则跳过不花 token |
| `AMBIENT_COOLDOWN` | 否 | `15` | 同一群两次主动判断的最小间隔（秒），防止刷屏和持续消耗额度 |
| `HISTORY_TURNS` | 否 | `8` | 每个会话保留的近期对话轮数（一轮 = 用户 + Ayane 两条），`0` 表示关闭近期上下文 |
| `MAX_INPUT_CHARS` | 否 | `500` | 单条用户消息进入模型的最大字符数 |
| `SUMMARY_ENABLED` | 否 | `true` | 是否开启 AI 摘要压缩；`false` 时溢出对话直接丢弃，不调用总结 |
| `SUMMARY_MAX_CHARS` | 否 | `800` | 单会话合并后的长期摘要最大字符数 |
| `SUMMARY_BATCH_CHARS` | 否 | `300` | 待压缩旧对话达到多少字符（或约半个上下文窗口）时触发一次 AI 总结 |
| `MEMORY_FILE` | 否 | `data/memory.json` | 单文件记忆路径 |
| `PERSONA_FILE` | 否 | - | 人设文件路径；留空、文件为空或不存在时使用通用 AI 聊天助手人设（`.env.example` 默认指向仓库自带的 `data/persona.txt` Ayane 示例） |
| `PERSONA_PROMPT` | 否 | - | 直接用环境变量提供人设文本，优先级高于 `PERSONA_FILE` |
| `BOT_NAME` | 否 | `Ayane` | Bot 名称，用于提醒词/上下文/摘要中的自称 |
| `BOT_ALIASES` | 否 | `Ayane,绫音` | 群聊点名别名，逗号或空格分隔；未设置时若修改了 `BOT_NAME` 则只认 `BOT_NAME` |
| `TIMEZONE` | 否 | `Asia/Shanghai` | 当前时间和聊天记录时间戳使用的时区，需为 IANA 时区名 |
| `QQ_SANDBOX` | 否 | `false` | 使用 QQ 沙箱环境时设为 `true` |

`QQ_APPID` + `QQ_SECRET` 与 `TELEGRAM_BOT_TOKEN` 至少填写一组；只填一半 QQ 凭据会直接报配置错误。

## 关于 QQ 群聊

QQ 官方平台对群机器人有两条不同的消息通道：

| 群设置 | 推送事件 | 行为 |
| --- | --- | --- |
| 默认（仅 @） | `GROUP_AT_MESSAGE_CREATE` | 被 @ 时回复 |
| 开启「获取群内全部消息」 | `GROUP_MESSAGE_CREATE` | 全量消息；被 @ 或叫「Ayane」「绫音」直接回复，其余交给 AI 判断是否主动接话 |

注意事项：

- 机器人必须在群内，且被 `@` 才会触发默认通道
- 生产环境需要机器人上线审核通过；开发阶段只在「沙箱配置」里添加的群生效
- 被动回复有效期 5 分钟，只能回复刚收到的那条消息
- 群成员昵称来自事件体的 `author.member_nickname` / `author.username`，无需额外接口

## 关于 Telegram

Telegram 适配使用 Bot API 长轮询（`getMe` / `getUpdates` / `sendMessage`），不需要配置 Webhook、域名或入站端口，容器只需能访问 Telegram API。

- 私聊：所有文本消息都直接交给机器人
- 群聊：消息 `@机器人用户名`、回复机器人的消息、或内容包含 `BOT_ALIASES` 中的名字（默认「Ayane」「绫音」）时视为点名，直接回复；其余消息按 `GROUP_AMBIENT_REPLY` / `AMBIENT_COOLDOWN` 规则决定是否主动接话
- 群聊上下文里的发言人使用 Telegram 的 `first_name` + `last_name`（没有时退回 `@username` 或 `tg` 尾号）
- 机器人自己的消息会被忽略，避免自我循环
- 会话键为 `telegram:{chat_id}`，QQ 与 Telegram 的上下文独立；`important` 长期记忆共享

Telegram 群默认开启 Privacy Mode，机器人只能收到 @ 它的消息。想让机器人读取群内全部消息、主动判断是否接话：

1. 在 @BotFather 中发送 `/setprivacy`，选择该机器人，设置为 `Disable`
2. 将机器人移出群再重新拉入（或设为群管理员），让新隐私设置生效
3. 确认 `/setprivacy` 或 BotFather 中没有限制群消息接收

## 自定义人设与名称

不配置人设时，默认使用通用助手人设：`你是一个AI聊天助手，目前在聊天软件中与用户进行交流。`

仓库在 `data/persona.txt` 提供了 Ayane 人设示例，`.env.example` 默认配置为：

```env
PERSONA_FILE=data/persona.txt
BOT_NAME=Ayane
BOT_ALIASES=Ayane,绫音
```

想换成自己的角色，直接编辑 `data/persona.txt`，或把 `PERSONA_FILE` 指向其他文件：

```env
PERSONA_FILE=data/persona.txt
BOT_NAME=小助手
BOT_ALIASES=小助手,小助
```

规则：

- `PERSONA_FILE` 指向的人设文件会在每次回复前重新读取，修改后无需重启
- 未配置 `PERSONA_FILE` / `PERSONA_PROMPT`，或文件为空/不存在时，使用通用人设
- `PERSONA_PROMPT` 可直接提供人设文本，优先级高于 `PERSONA_FILE`
- `BOT_NAME` 用于上下文前缀、摘要提示和「认为重要的事」标题；`BOT_ALIASES` 用于判断群聊里是否在叫机器人
- JSON 输出协议（`thought` / `send` / `message` / `remember` / `forget`）由程序固定，修改人设不会影响解析
- `memory.json` 中的 `persona` 字段会同步为当前生效的人设内容，便于查看

## 工作方式

```text
QQ 网关 (WebSocket) / Telegram Bot API (长轮询)
      │
      ▼
  平台事件解析与去重 ──► 是否点名 ──► 本地节流
                                        │
                                        ▼
     读取 data/memory.json（当前时间 / 人设 / 格式 / 重要的事 / 摘要 / 带时间戳的近期上下文）
                                        │
                                        ▼
                          AI 模型单次请求 ──► 回复 / 沉默
                                        │
                                        ▼
               写回记忆文件（追加本轮、记录 remember / forget）
                                        │
                                        ▼
          被挤出的旧对话进入待压缩队列 ──► 达到阈值时 AI 总结并合并进 summaries
```

模型返回约定为（`thought` 在 `send` 之前，先思考再决定）：

```json
{"thought": "该不该回、为什么", "send": true, "message": "要发送的话", "remember": "", "forget": []}
```

`remember` 是可选的长期记忆：当对方透露名字、喜好、约定等信息时，Ayane 可以用一句短话记下，程序会追加到记忆文件的 `important` 列表。

`forget` 是可选的遗忘列表：只能填写当前 `important` 中已经存在、且过时/矛盾/不再需要保留的完整原文，每次最多 3 条；程序只会删除完全匹配的已有条目，不会误删其他记忆。

思考与记忆都会写进日志：

```
思考：对方在直接问我，应该回答
记住：对方叫小明，喜欢蓝色
已遗忘重要事项：对方喜欢蓝色
已回复，类型=群聊@，会话=group:xxx，内容=...
```

被 @ 或私聊时，如果模型仍然选择沉默，会自动带上「必须回复」再问一次，避免该答不答。

### 记忆文件与伪无限上下文

`data/memory.json` 是一个可读的 JSON 文件：

```json
{
  "persona": "你是一个AI聊天助手，目前在聊天软件中与用户进行交流。",
  "format": "按「先思考、再回答」的顺序输出一个 JSON 对象……",
  "important": ["对方叫小明，喜欢蓝色"],
  "summaries": {
    "group:xxxx": "之前群里聊过……（AI 整理的长期摘要）"
  },
  "pending": {
    "group:xxxx": ["[2026-12-31 21:05] 较早但尚未压缩的对话行"]
  },
  "contexts": {
    "telegram:123": [
      "[2026-12-31 21:05] 小明：在吗",
      "[2026-12-31 21:05] Ayane：在的，怎么啦？"
    ]
  }
}
```

- 每个会话在 `contexts` 中最多保留 `HISTORY_TURNS` 轮（默认 8 轮，即 16 行）
- `SUMMARY_ENABLED=false` 时关闭摘要压缩：超出窗口的旧行直接丢弃，不写入 `pending`
- 开启时，超出窗口被删除的旧行不会直接丢掉，而是进入 `pending` 待压缩队列
- 当 `pending` 字数达到 `SUMMARY_BATCH_CHARS`（或行数达到约半个上下文窗口）时，调用 AI 把「已有摘要 + 新的旧对话片段」合并成新的 `summaries[会话]`，随后清空 `pending`；总结时可遗忘过时、一次性或重复内容
- 摘要长度限制在 `SUMMARY_MAX_CHARS` 内；若模型仍超过上限，会再压缩一次，最后兜底也在句子边界结束，避免从句子中间硬截断
- 摘要失败或为空时保留 `pending`，下次继续重试，不会丢失旧对话
- 每次回复前都会从磁盘重新读取该文件，把当前时间、人设、重要事项、该会话摘要、本会话近期记录一并放进系统提示，因此可以持续对话而不怕上下文窗口被裁空
- 聊天记录每行格式为 `[YYYY-MM-DD HH:MM] 发言人：内容`，时间按 `TIMEZONE` 生成；`pending` 和摘要中也会保留这些时间信息，回答时间/日期/先后顺序时以这些时间戳为准
- 人设来自 `PERSONA_PROMPT` / `PERSONA_FILE`，未配置或文件不可用时使用通用 AI 聊天助手人设，每次回复前重读；JSON 格式规则仍以代码为准，升级后会自动同步。`important`、`summaries`、`pending`、`contexts` 会保留
- `important` 最多保留 20 条，可通过 `forget` 字段让 AI 主动遗忘过时/矛盾内容，`remember` 和上下文都会自动去重、限长
- 上下文记录的是纯文本，便于阅读；JSON 格式规则固定在提示末尾，避免模型被历史文本带偏

调用层具备以下容错：

- **JSON 模式空内容**：DeepSeek 官方文档说明 `response_format: json_object` 偶发返回空 `content`。遇到空内容时，仅本次请求关闭 JSON 模式重试并直接采用纯文本结果；下一条消息仍优先走 JSON 模式，不会永久退化成纯文本
- **参数不兼容**：自定义 OpenAI 兼容平台若以 400 拒绝 `thinking` 或 `response_format`，会自动去掉对应参数后重试
- **瞬时错误**：HTTP 429 / 5xx 或网络异常等待 1.5 秒重试一次；401 等鉴权错误不重试
- **启动异常**：QQ 网关或 Telegram 轮询连接失败/运行异常时自动等待 5 秒（Telegram 轮询内部为 3 秒）重建连接，不会直接退出容器
- **解析兜底**：兼容代码块、夹带说明文字、缺引号 key 等非严格输出；模型没返回 JSON 时把文本本身作为回复发送

### 省 token 建议

额度紧张时可以：

1. 将 `HISTORY_TURNS=0` 关闭近期上下文，或调低轮数
2. `GROUP_AMBIENT_REPLY=false` 或调大 `AMBIENT_COOLDOWN`，减少群聊主动判断次数
3. 调大 `SUMMARY_BATCH_CHARS`，让摘要压缩更少触发；或调小 `SUMMARY_MAX_CHARS`
4. 通过 `API_KEY` / `API_BASE_URL` / `API_MODEL` 切换到更便宜的中转或第三方模型

## 项目结构

```text
app.py              机器人全部逻辑（配置、QQ/Telegram 接入、模型调用、单文件记忆与摘要）
data/persona.txt    Ayane 人设示例，可编辑或替换为自定义人设
tests/test_app.py   单元测试（40 项）
Dockerfile          镜像构建
compose.yaml        一键启动（已挂载 ayane-data 卷）
requirements.txt    Python 依赖
.env.example        环境变量模板
.github/workflows/docker.yml  推送 v* 标签时自动构建并发布 GHCR 镜像
```

## 本地测试

```bash
pip install -r requirements.txt
python -m unittest discover -s tests -v
```

## 排查

先看日志：

```bash
docker compose logs -f ayane
```

| 日志 | 含义 |
| --- | --- |
| `收到群聊@，会话=... 点名=True` | QQ 事件已到达 |
| `收到 Telegram 更新，会话=... 点名=...` | Telegram 消息已到达 |
| `AI 选择不回复` | 模型判断不需要回复 |
| `收到群消息 ... 点名=False` | 未点名的群聊进入主动发言判断 |
| `已回复，类型=...` | 发送成功 |
| `记住：...` | 本轮 `remember` 已追加到记忆文件的重要事项 |
| `已将 N 条旧对话压缩进记忆摘要` | 超出上下文窗口的旧对话已被 AI 总结进 `summaries` |
| `压缩旧对话失败` | 摘要请求失败，待压缩片段已保留，下次会重试 |
| `读取记忆文件失败` | 文件损坏或无权限，会沿用内存中的记忆继续运行 |
| `人设文件为空或不存在...使用回退人设` | `PERSONA_FILE` 不可用，已回退为通用 AI 聊天助手人设 |
| `模型返回空内容 ... 关闭 JSON 模式重试本次请求` | 本次请求降级为纯文本，下一条仍用 JSON 模式 |
| `模型返回空内容 ... 关闭 thinking 重试` | thinking 占用了输出额度 |
| `模型未返回 JSON，按纯文本回复处理` | 模型没守格式，但内容已正常发出 |
| `平台不接受 thinking 参数` | 自定义平台不支持该字段，已自动省略 |
| `QQ 机器人连接或运行异常，5 秒后重建连接` | QQ 网关或网络抖动，正在自动重连 |
| `Telegram 机器人连接或运行异常，5 秒后重建连接` | Telegram 连接异常，正在自动重连 |
| `Telegram 轮询失败，3 秒后重试` | 长轮询临时网络错误，会自动继续 |
| `AI 模型返回 HTTP 503，1.5 秒后重试一次` | 模型平台瞬时故障，正在重试 |
| 完全没有日志（QQ） | 检查是否 @、沙箱配置、机器人是否上线 |
| 完全没有日志（Telegram 群） | 检查群隐私模式是否关闭、是否 @ 机器人或叫名字 |
| `11253` / `应用无接口访问权限`（QQ） | 调用了需要白名单的接口 |

## 许可

仅供个人学习与自用。
