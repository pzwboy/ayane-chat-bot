# Ayane QQ Bot

一个基于 QQ 开放平台官方 API 的聊天机器人，由 DeepSeek 驱动，采用 Ayane（绫音）人设：戴眼镜、好奇心旺盛、话不多的高二女生。

支持 QQ 群聊、好友私聊、频道 @ 与频道私信。收到消息后由模型自己判断要不要回复，不回复时不产生任何消息。

## 特性

- 群聊 @、群聊全量消息、C2C 私聊、频道 @、频道私信五种入口
- 单次请求同时完成「是否回复」判断与「回复内容」生成，token 消耗低
- 群聊消息自动带上发言人昵称，上下文按群共享，接近真人群聊的阅读体验
- 单文件记忆 `data/memory.json`：人设、JSON 格式、各会话压缩上下文和 Ayane 认为重要的事，回复前重新读取
- 消息去重、主动发言冷却、异常自动重连
- 非 root 运行、无对外端口、仅需出站连接
- 支持任意 OpenAI 兼容平台，留空则使用 DeepSeek 官方

## 快速开始

### 1. 准备凭据

- QQ 开放平台（https://q.qq.com）创建机器人，获取 `AppID` 与 `AppSecret`
- DeepSeek 开放平台（https://platform.deepseek.com）创建 API Key

### 2. 配置

```bash
cp .env.example .env
```

编辑 `.env`，至少填写：

```env
QQ_APPID=你的AppID
QQ_SECRET=你的AppSecret
DEEPSEEK_API_KEY=sk-xxx
```

### 3. 启动

Docker Compose：

```bash
docker compose up -d --build
docker compose logs -f ayane
```

或使用预构建镜像：

```bash
curl -LO https://github.com/pzwboy/ayane-qq-bot/releases/download/v1.1.0/ayane-qq-bot-v1.1.0.tar.gz
docker load -i ayane-qq-bot-v1.1.0.tar.gz

docker run -d \
  --name ayane \
  --env-file .env \
  -v ayane-data:/app/data \
  --restart unless-stopped \
  ayane-qq-bot:v1.1.0
```

`-v ayane-data:/app/data` 用于持久化记忆文件，删除重建容器后上下文和重要事项不会丢失。

本地运行：

```bash
pip install -r requirements.txt
python app.py
```

## 环境变量

| 变量 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `QQ_APPID` | 是 | - | QQ 机器人 AppID |
| `QQ_SECRET` | 是 | - | QQ 机器人 AppSecret |
| `DEEPSEEK_API_KEY` | 是 | - | DeepSeek API Key（使用自定义平台时可不填） |
| `API_KEY` | 否 | - | 自定义平台 Key，填写后覆盖 `DEEPSEEK_API_KEY` |
| `API_BASE_URL` | 否 | `https://api.deepseek.com` | 自定义平台地址，自动拼接 `/chat/completions` |
| `API_MODEL` | 否 | `deepseek-flash` | 模型名称 |
| `DEEPSEEK_THINKING` | 否 | `disabled` | 模型原生 thinking 开关，`enabled` 时思考 token 与正文共用额度，容易导致空回复 |
| `AI_DECIDE_REPLY` | 否 | `true` | 是否让模型决定回不回；`false` 则必回 |
| `GROUP_AMBIENT_REPLY` | 否 | `true` | 群内未点名时是否交给模型判断并主动接话；`false` 则跳过不花 token |
| `AMBIENT_COOLDOWN` | 否 | `15` | 同一群两次主动判断的最小间隔（秒），防止刷屏和持续消耗额度 |
| `HISTORY_TURNS` | 否 | `8` | 每个会话在记忆文件中保留的对话轮数（一轮 = 用户 + Ayane 两条），`0` 表示关闭上下文 |
| `MAX_INPUT_CHARS` | 否 | `500` | 单条用户消息进入模型的最大字符数 |
| `MEMORY_FILE` | 否 | `data/memory.json` | 单文件记忆路径 |
| `QQ_SANDBOX` | 否 | `false` | 使用 QQ 沙箱环境时设为 `true` |

## 关于群聊

QQ 官方平台对群机器人有两条不同的消息通道：

| 群设置 | 推送事件 | 行为 |
| --- | --- | --- |
| 默认（仅 @） | `GROUP_AT_MESSAGE_CREATE` | 被 @ 时回复 |
| 开启「获取群内全部消息」 | `GROUP_MESSAGE_CREATE` | 全量消息；被 @ 或叫「Ayane」「绫音」直接回复，其余交给 AI 判断是否主动接话 |

主动发言的节流：未点名的群消息在本地先过一道检查（内容至少 2 字、同一群两次判断间隔不小于 `AMBIENT_COOLDOWN` 秒），通过后才调用 API，由模型在 JSON 中决定 `send=true/false`。想完全关闭可设 `GROUP_AMBIENT_REPLY=false`。

注意事项：

- 机器人必须在群内，且被 `@` 才会触发默认通道
- 生产环境需要机器人上线审核通过；开发阶段只在「沙箱配置」里添加的群生效
- 被动回复有效期 5 分钟，只能回复刚收到的那条消息
- 群成员昵称来自事件体的 `author.member_nickname` / `author.username`，无需额外接口

## 工作方式

```text
QQ 网关 (WebSocket)
      │  GROUP_AT_MESSAGE_CREATE / GROUP_MESSAGE_CREATE / C2C_MESSAGE_CREATE ...
      ▼
  事件解析与去重 ──► 是否点名 ──► 本地节流
                                   │
                                   ▼
              读取 data/memory.json（人设 / 格式 / 重要的事 / 本会话上下文）
                                   │
                                   ▼
                         DeepSeek 单次请求 ──► 回复 / 沉默
                                   │
                                   ▼
              写回记忆文件（追加本轮、压缩旧上下文、记录 remember）
```

模型返回约定为（`thought` 在 `send` 之前，先思考再决定）：

```json
{"thought": "该不该回、为什么", "send": true, "message": "要发送的话", "remember": ""}
```

`remember` 是可选的长期记忆：当对方透露名字、喜好、约定等信息时，Ayane 可以用一句短话记下，程序会追加到记忆文件的 `important` 列表。

思考与记忆都会写进日志：

```
思考：对方在直接问我，应该回答
记住：对方叫小明，喜欢蓝色
已回复，类型=群聊@，会话=group:xxx，内容=...
```

被 @ 或私聊时，如果模型仍然选择沉默，会自动带上「必须回复」再问一次，避免该答不答。

### 记忆文件

`data/memory.json` 是一个可读的 JSON 文件：

```json
{
  "persona": "你的网名是Ayane（绫音）……",
  "format": "按「先思考、再回答」的顺序输出一个 JSON 对象……",
  "important": ["对方叫小明，喜欢蓝色"],
  "contexts": {
    "c2c:xxxx": ["小明：在吗", "Ayane：在的，怎么啦？"]
  }
}
```

- 每次回复前都会从磁盘重新读取该文件，人设、格式、重要事项和本会话最近记录一并放进系统提示
- 人设与格式规则以代码为准，升级后会自动同步；`important` 和 `contexts` 会保留
- 每个会话最多保留 `HISTORY_TURNS` 轮（默认 8 轮，即 16 行），超出后丢弃最旧记录，实现简单压缩
- `important` 最多保留最近 20 条，`remember` 字段和上下文都会自动去重、限长
- 上下文记录的是纯文本，便于阅读；JSON 格式规则固定在提示末尾，避免模型被历史文本带偏

调用层具备以下容错：

- **JSON 模式空内容**：DeepSeek 官方文档说明 `response_format: json_object` 偶发返回空 `content`。遇到空内容时，仅本次请求关闭 JSON 模式重试并直接采用纯文本结果；下一条消息仍优先走 JSON 模式，不会永久退化成纯文本
- **参数不兼容**：自定义 OpenAI 兼容平台若以 400 拒绝 `thinking` 或 `response_format`，会自动去掉对应参数后重试
- **瞬时错误**：HTTP 429 / 5xx 或网络异常等待 1.5 秒重试一次；401 等鉴权错误不重试
- **启动异常**：QQ 网关连接失败或运行中异常时自动等待 5 秒重建客户端，不会直接退出容器
- **解析兜底**：兼容代码块、夹带说明文字、缺引号 key 等非严格输出；模型没返回 JSON 时把文本本身作为回复发送

### 省 token 建议

额度紧张时可以：

1. 将 `HISTORY_TURNS=0` 关闭上下文，或调低轮数
2. `GROUP_AMBIENT_REPLY=false` 或调大 `AMBIENT_COOLDOWN`，减少群聊主动判断次数
3. 通过 `API_KEY` / `API_BASE_URL` / `API_MODEL` 切换到更便宜的中转或第三方模型

## 项目结构

```text
app.py            机器人全部逻辑（配置、事件、模型调用、记忆）
tests/test_app.py 单元测试（24 项）
Dockerfile        镜像构建
compose.yaml      一键启动（已挂载 ayane-data 卷）
requirements.txt  Python 依赖
.env.example      环境变量模板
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
| `收到群聊@消息 ... 点名=True` | 事件已到达 |
| `AI 选择不回复` | 模型判断不需要回复 |
| `收到群消息 ... 点名=False` | 未点名的群聊进入主动发言判断 |
| `已回复，类型=...` | 发送成功 |
| `记住：...` | 本轮 `remember` 已追加到记忆文件的重要事项 |
| `读取记忆文件失败` | 文件损坏或无权限，会沿用内存中的记忆继续运行 |
| `模型返回空内容 ... 关闭 JSON 模式重试本次请求` | 本次请求降级为纯文本，下一条仍用 JSON 模式 |
| `模型返回空内容 ... 关闭 thinking 重试` | thinking 占用了输出额度 |
| `模型未返回 JSON，按纯文本回复处理` | 模型没守格式，但内容已正常发出 |
| `平台不接受 thinking 参数` | 自定义平台不支持该字段，已自动省略 |
| `机器人连接或运行异常，5 秒后重建连接` | QQ 网关或网络抖动，正在自动重连 |
| `DeepSeek 返回 HTTP 503，1.5 秒后重试一次` | 瞬时故障，正在重试 |
| 完全没有日志 | 检查是否 @、沙箱配置、机器人是否上线 |
| `11253` / `应用无接口访问权限` | 调用了需要白名单的接口 |

## 许可

仅供个人学习与自用。
