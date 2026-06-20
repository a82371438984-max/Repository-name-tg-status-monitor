# Telegram 在线状态检查

一个 macOS 本地运行的 Telegram 用户在线状态监控工具。它使用 Telethon 查询用户名状态，按状态分类，保存到 SQLite，并支持单次检查、定时监控、最新状态表格和 CSV 导出。

## 功能

- 使用 Telethon 登录 Telegram
- 支持 `.env` 配置：`TG_API_ID`、`TG_API_HASH`、`TG_PHONE`、`TG_SESSION_NAME`
- 支持 `users.csv` 用户名输入，自动忽略空值、去重、补全 `@`
- 支持本地 Streamlit 控制面板，导入 `.csv`、`.txt`、`.xlsx`
- 支持 SQLite 保存历史记录
- 支持 `logs/app.log` 运行日志
- 支持 `check`、`monitor`、`latest`、`export`、`init`、`dashboard`
- 自动记录 `FloodWait`、失败原因和查询结果
- 不使用截图识别

## 安装

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## 初始化项目

```bash
python -m tg_status_monitor init
```

这个命令会生成：

- `users.csv` 示例文件
- `.env.example` 配置示例
- `telegram_status.sqlite3` 数据库文件

把 `.env.example` 复制为 `.env`，然后填写真实配置：

```bash
cp .env.example .env
```

```dotenv
TG_API_ID=your_api_id
TG_API_HASH=your_api_hash
TG_PHONE=your_phone_number
TG_SESSION_NAME=telegram_status
```

## 获取 TG_API_ID / TG_API_HASH

1. 打开 [my.telegram.org](https://my.telegram.org)。
2. 使用你的 Telegram 手机号登录。
3. 进入 `API development tools`。
4. 创建一个应用，应用名和短名称可以自行填写。
5. 页面会显示 `api_id` 和 `api_hash`。
6. 把它们填到 `.env` 的 `TG_API_ID` 和 `TG_API_HASH`。

不要把 `.env` 发给别人，也不要提交到 Git。

## 首次登录

第一次运行 `check` 或 `monitor` 时，Telethon 会创建 session 文件，例如：

```text
telegram_status.session
```

运行：

```bash
python -m tg_status_monitor check users.csv
```

如果没有可用 session，程序会提示输入 Telegram 验证码。账号开启两步验证时，还会继续提示输入 Telegram 密码。登录成功后，下次运行会复用 session 文件。

## 创建 users.csv

必须包含 `username` 字段：

```csv
username
@telegram
durov

```

说明：

- `username` 是必需字段。
- 空 username 会被忽略。
- 重复 username 会自动去重。
- 不带 `@` 的 username 会自动补成 `@username`。

## 使用命令

启动本地控制面板：

```bash
python -m tg_status_monitor dashboard
```

启动后访问：

```text
http://localhost:8501
```

控制面板仅本机使用，不上传 Telegram API 信息。页面会自动自检 `.env`、Telegram 配置、session、`users.csv`、数据库、日志目录和导出目录。控制面板支持导入 `.csv`、`.txt`、`.xlsx` 用户名文件，保存为当前 `users.csv` 后可直接点击按钮执行检查；页面会自动显示最新结果，也支持导出 CSV、查看或清空日志。

导入用户名时会自动去空行、去重、补全 `@`。程序不会删除 `users.csv` 中的用户名；无效用户名只会标注为 `无效用户名`，不会被清理。控制面板表格和导出的 CSV 均使用中文字段名、中文状态和泰国时间。

### API 账号库

控制面板提供 `API 账号库` 模块，最多可保存 100 个 Telegram API 账号配置。每个账号包含账号名称、`api_id`、`api_hash`、手机号、`session_name`、启用状态、登录状态、最近使用时间、冷却到期时间和备注。页面展示 `api_hash` 时会脱敏；删除账号只删除配置，不默认删除 session 文件。

添加 API 账号后可点击 `测试登录`。登录状态以 Telethon 实际授权结果为准：程序会使用该账号的 `session_name` 创建 client，执行 `connect()` 和 `is_user_authorized()`；只有授权有效才显示 `已登录`。如果 session 文件不存在会显示 `未登录 / session 文件不存在`，session 存在但未授权会提示重新登录。验证码登录成功后会立即复查授权状态并刷新表格，备注显示 `登录成功`。

检查时支持两种模式：

- `自动分配`：使用所有已启用、已登录且不在冷却期的 API 账号，按账号库顺序轮流分配。
- `手动选择`：只使用本次勾选的 API 账号，按勾选顺序轮流分配；未勾选会提示至少选择一个。

控制面板还支持两种检查执行模式：

- `多 API 并发`：默认推荐。每个可用 API 账号启动一个独立 worker，从共享队列领取 username；同一个 API 两次真实 Telegram 查询之间至少间隔 3 秒，不同 API 可以同时工作。
- `串行轮询`：保留原有单线程轮询方式，适合作为稳定备用模式。

同一个 API 账号两次真实 Telegram 查询之间至少间隔 3 秒；机器人用户名不会调用 Telegram API，也不占用轮询次数。如果账号触发 Telegram `FloodWait`，程序会尊重限制，记录冷却到期时间并暂停使用该账号；本轮会跳过该账号继续使用下一个可用账号，不会死循环，也不会绕过 Telegram 限流。新添加的 API 账号不会强行切换到正在运行的检查任务，会从下一轮任务开始生效。没有可用 API 账号时，CLI 会回退使用 `.env` 单账号配置。

并发模式中，某个 API 触发 `FloodWait` 或 session/连接异常时，只会暂停该 API worker，当前 username 会放回队列交给其他可用 API。点击 `终止单次检查` 后，所有 worker 停止领取新任务，正在查询中的 username 完成后停止，已完成结果保留，未检查 username 不写入错误结果。

单次检查：

```bash
python -m tg_status_monitor check users.csv
```

`check` 会显示开始检查、当前正在检查的用户、每个用户完成后的分类，以及最终保存记录数。

定时监控，每 300 秒检查一次：

```bash
python -m tg_status_monitor monitor users.csv --interval 300
```

`monitor` 启动后会显示 `监控已启动，interval=300 秒，按 Ctrl+C 停止`。每一轮会显示轮次、用户数量、当前正在检查的用户、保存记录数和下一轮等待时间。按 `Ctrl + C` 可以优雅停止，终端会显示 `已停止监控`。

每轮完成后会输出状态统计汇总，便于快速查看本轮用户名的分布。

查看最新状态表格：

```bash
python -m tg_status_monitor latest
```

输出列包括：

```text
用户名  昵称  状态分类  最后在线时间  检查时间  错误信息
```

`latest` 默认不显示数据库里的原始状态值，分类会中文化，例如 `hidden` 显示为 `隐私隐藏`。最后在线时间和检查时间按泰国时间显示，格式为 `YYYY-MM-DD HH:MM:SS`。

表格底部会输出统计汇总：

```text
统计汇总：
总数：...
在线：...
最近在线：...
离线：...
隐私隐藏：...
无效用户名：...
未知：...
```

导出最新状态：

```bash
python -m tg_status_monitor export
```

导出时会同时生成两份文件：

- 最新结果文件：`exports/latest_status.csv`
- 历史备份文件：例如 `exports/2026年6月15日上午2点38分-19条数据.csv`

`latest_status.csv` 会被每次导出覆盖，用于固定路径读取和查看最新结果。泰国时间命名 CSV 不会覆盖，用于历史留档。两个文件内容相同是正常现象：一个方便固定读取，一个方便保留每次导出的备份。导出完成后会显示文件路径、记录数，并输出状态统计汇总。

导出最新状态到自定义路径：

```bash
python -m tg_status_monitor export latest_status.csv
```

导出全部历史：

```bash
python -m tg_status_monitor export history.csv --history
```

导出 CSV 字段包括：

```text
用户名,昵称,状态分类,最后在线时间,检查时间,使用账号,说明,错误信息
```

CSV 使用 `utf-8-sig` 编码，方便 WPS / Excel 打开中文不乱码。CSV 不导出数据库原始状态字段，`状态分类` 直接使用最终可读状态，例如 `最近在线`、`今天`、`昨天`、`最近在线于 2026`、`很久没上线`、`隐私隐藏`、`无效用户名`、`机器人账号`；数据库中仍保留 `recently`、`hidden`、`last_month`、`invalid_username`、`bot_username` 等原始状态，方便调试。`说明` 列会保留更完整的状态解释和具体时间。

如果最近一次检查被终止、暂停或失败，导出的 CSV 会在主表后追加任务状态备注，例如 `检查任务状态`、`最后检查用户名`、`最后使用API`、`已完成数量`、`总数量`、`终止时间`。正常完成时也会追加 `检查任务状态=正常完成` 和完成数量，方便在 WPS / Excel 中确认本次导出对应的检查任务状态。

也可以不用 `.env`，直接传参数：

```bash
python -m tg_status_monitor check users.csv \
  --api-id your_api_id \
  --api-hash your_api_hash \
  --phone your_phone_number \
  --session telegram_status
```

## 日志

运行日志写入：

```text
logs/app.log
```

日志会记录：

- 每次检查开始和结束
- 每个 username 的查询结果
- 用户不存在、用户名无效等失败原因
- `FloodWait` 等待秒数
- 未预期异常

## 状态分类

- `online`: 当前在线
- `recently`: 最近在线
- `last_week`: 一周内在线
- `last_month`: 一个月内在线
- `offline`: 已离线，并记录最后在线时间
- `hidden`: 原始状态，表示用户隐藏了在线时间或不可见；在 `latest` 和导出 CSV 的 `category` 中显示为 `隐私隐藏`
- `invalid_username`: Telegram 无法解析该 username；在 `latest` 和导出 CSV 的 `category` 中显示为 `无效用户名`
- `bot_username`: 疑似机器人用户名；在检查前直接标注为 `无效用户名`，不调用 Telegram API 查询在线状态
- `unknown`: 无法判断或查询失败

## 真实运行排错

验证码错误：

确认你输入的是 Telegram 发来的最新验证码，不要输入短信或 App 里过期的旧验证码。重新运行命令后再输入新的验证码。

两步验证：

如果 Telegram 开启了 Two-Step Verification，验证码之后还会要求输入密码。这里输入的是 Telegram 两步验证密码，不是手机验证码。

FloodWait：

Telegram 会限制过于频繁的请求。程序会记录 `FloodWait` 到 `logs/app.log`，等待 Telegram 要求的秒数后重试。大量用户名建议调大 `--delay` 或 `--interval`。

用户不存在：

当 Telegram 返回 `No user has "xxx" as username`、`Could not find the input entity`、`username not found`、`invalid username` 等解析失败时，程序会保留该用户名，不会修改或删除 `users.csv`。`latest` 和导出 CSV 的 `状态分类` 会显示为 `无效用户名`，`最后在线时间` 为空，`说明` 为 `Telegram 无法解析该用户名，可能不存在、已改名或不是公开用户名`。常见英文错误会在展示层转为中文，数据库仍保留原始错误信息。

机器人用户名：

用户名以 `_bot` 或 `bot` 结尾时会被识别为机器人用户名，大小写不敏感，例如 `@zbzhushou_bot`、`@xxx_bot`、`@xxxbot`、`@Test_Bot`、`@abcBOT`。机器人用户名会被保留，不会从 `users.csv` 删除；检查时不会调用 Telegram API，不查询在线时间，不读取 `entity.status`。系统会直接标注为 `状态分类=机器人账号`、`说明=该账号是机器人用户名，不支持在线状态查询`、`错误信息=机器人用户名，已跳过在线状态检查`。

被隐私限制：

Telegram 用户可以隐藏在线状态。原始状态为 `hidden` 时，`latest` 表格和导出 CSV 的 `category` 会显示为 `隐私隐藏`，`raw_status` 保留 `hidden`，`description` 写入 `Telegram 隐私限制，无法获取精确最后在线时间`。有些隐私场景也可能显示为 `recently`、`last_week` 或 `last_month`，这些状态通常也拿不到精确 `last_seen_at`。

session 文件损坏：

如果反复登录失败或 session 异常，退出程序后删除 `TG_SESSION_NAME` 对应的 `.session` 文件，例如：

```bash
rm telegram_status.session
```

然后重新运行 `check`，按提示完成首次登录。

## 项目结构

```text
tg_status_monitor/
├── __init__.py
├── __main__.py
├── config.py
├── logging_config.py
├── telegram_client.py
├── classifier.py
├── db.py
├── checker.py
├── exporter.py
└── cli.py
```
