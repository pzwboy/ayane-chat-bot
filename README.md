# Ayane QQ Bot

一个基于 QQ 开放平台官方 API 的聊天机器人，由 DeepSeek 驱动，采用 Ayane（绫音）人设：戴眼镜、好奇心旺盛、话不多的高二女生。

支持 QQ 群聊、好友私聊、频道 @ 与频道私信。收到消息后由模型自己判断要不要回复，不回复时不产生任何消息。

## 特性

- 群聊 @、群聊全量消息、C2C 私聊、频道 @、频道私信五种入口
- 单次请求同时完成「是否回复」判断与「回复内容」生成，token 消耗低
- 群聊消息自动带上发言人昵称，上下文按群共享，接近真人群聊的阅读体验
- 有界内存上下文（默认 4 轮）、单会话上限保护、消息去重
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
curl -LO https://github.com/pzwboy/ayane-qq-bot/releases/download/v1.0.2/ayane-qq-bot-v1.0.2.tar.gz
docker load -i ayane-qq-bot-v1.0.2.tar.gz

docker run -d \
  --name ayane \
  --env-file .env \
  --restart unless-stopped \
  ayane-qq-bot:v1.0.2
```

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
| `GROUP_AMBIENT_REPLY` | 否 | `false` | 群内未点名时是否交给模型判断，开启后每条群消息都会调用 API |
| `HISTORY_TURNS` | 否 | `4` | 每个会话保留的对话轮数，`0` 表示关闭上下文 |
| `MAX_INPUT_CHARS` | 否 | `500` | 单条用户消息进入模型的最大字符数 |
| `QQ_SANDBOX` | 否 | `false` | 使用 QQ 沙箱环境时设为 `true` |

## 关于群聊

QQ 官方平台对群机器人有两条不同的消息通道：

| 群设置 | 推送事件 | 行为 |
| --- | --- | --- |
| 默认（仅 @） | `GROUP_AT_MESSAGE_CREATE` | 被 @ 时回复 |
| 开启「获取群内全部消息」 | `GROUP_MESSAGE_CREATE` | 全量消息；被 @ 或叫「Ayane」「绫音」时回复，其余默认跳过 |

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
  事件解析与去重 ──► 是否点名 ──► DeepSeek 单次请求 ──► 回复 / 沉默
                        │
                        └─ 未点名且未开启全量回复：直接跳过，不消耗 token
```

模型返回约定为（`thought` 在 `send` 之前，先思考再决定）：

```json
{"thought": "该不该回、为什么", "send": true, "message": "要发送的话"}
```

思考结果会写进日志，便于确认她为什么回复或沉默：

```
思考：对方在直接问我，应该回答
已回复，类型=群聊@，会话=group:xxx，内容=...
```

被 @ 或私聊时，如果模型仍然选择沉默，会自动带上「必须回复」再问一次，避免该答不答。

调用层具备以下容错：

- **JSON 模式空内容**：DeepSeek 官方文档说明 `response_format: json_object` 偶发返回空 `content`。遇到空内容会自动关闭 JSON 模式重试一次，后续请求沿用该结论，不重复踩坑
- **参数不兼容**：自定义 OpenAI 兼容平台若以 400 拒绝 `thinking` 或 `response_format`，会自动去掉对应参数后重试并记住
- **瞬时错误**：HTTP 429 / 5xx 或网络异常等待 1.5 秒重试一次；401 等鉴权错误不重试
- **解析兜底**：兼容代码块、夹带说明文字、缺引号 key 等非严格输出，无法解析时把文本本身作为回复发送

## 项目结构

```text
app.py            机器人全部逻辑（配置、事件、模型调用、历史）
tests/test_app.py 单元测试（20 项）
Dockerfile        镜像构建
compose.yaml      一键启动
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
| `已回复，类型=...` | 发送成功 |
| `模型未返回 JSON，按纯文本回复处理` | 模型没守格式，但内容已正常发出 |
| `模型返回空内容 ... 关闭 JSON 模式重试一次` | 触发空内容降级，第二条请求会正常返回 |
| `模型返回空内容 ... 关闭 thinking 重试` | thinking 占用了输出额度 |
| `平台不接受 thinking 参数` | 自定义平台不支持该字段，已自动省略 |
| `DeepSeek 返回 HTTP 503，1.5 秒后重试一次` | 瞬时故障，正在重试 |
| 完全没有日志 | 检查是否 @、沙箱配置、机器人是否上线 |
| `11253` / `应用无接口访问权限` | 调用了需要白名单的接口 |

## 许可

仅供个人学习与自用。
