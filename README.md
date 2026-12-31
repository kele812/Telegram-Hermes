# Telegram对接Hermes

Telegram 问答管理台为同一个 Telegram 机器人提供两种私聊方式。管理员使用自己的 Hermes Agent，访客使用独立的文字问答。中文管理页可以搜索用户、封禁和解封、设置每日限额、编辑超额提示和切换所有访客使用的模型。

## 运行方式

Hermes 通过本机 9136 端口轮询 Telegram。Telegram 问答管理台把管理员私聊转交 Hermes，访客仅调用兼容 OpenAI Chat Completions 的接口，只允许按需搜索和读取公开来源，不向访客开放服务器命令、管理权限或其他工具。群聊消息不转交。只运行一个 Telegram 轮询进程。

访客以 Telegram 数字 ID 区分。每次最多携带最近十轮历史（约 24000 字符上限），默认 30 分钟无活动后过期，可在「问答设置」中调整或关闭。发送 `/new` 或 `/start` 会重置上下文。重启服务也会清空访客上下文。封禁会停止后续回复并清除对应上下文。已提交到上游的请求可能仍会计费。

SQLite 保存账号标识、昵称、访问时间、计数、封禁状态和管理设置。访客消息正文只在内存中暂存，问答内容会发送至配置的模型服务。上线前请告知访客数据用途。管理员对话仍按 Hermes 自身设置处理。

## 访客联网问答

「问答设置」中的联网搜索默认开启。访客可直接说“帮我查一下”或“联网搜索”。模型最多发起两次工具调用，可以补查或按编号阅读搜索结果中的原文。系统附上检索到的来源链接。访客会话不加载所有者的记忆、文件或可执行工具。工具权限、模型提示和检索顺序与完整 Hermes 会话仍有差别。

搜索依赖当前服务器安装的 Hermes Agent 及其网页工具，使用独立的临时工作目录。搜索词会提交给外部搜索服务，请不要发送个人隐私或凭据。使用支持 Chat Completions 工具调用的模型。一次提问最多包含三次模型调用，模型和搜索服务可能额外计费，但仅扣一次访客问答额度。

默认在 `/home/hermes/.hermes` 下寻找 Hermes 安装及运行环境。可在 `/etc/maimai.conf` 用 `HERMES_SEARCH_PYTHON` 指定对应虚拟环境的 Python 路径。已在 Hermes Agent v1.1.2 环境测试。

## 部署前提

示例使用 Ubuntu 24.04、Python 3.12 和 systemd。需自行安装 Hermes Agent，示例网关服务名为 `hermes-telegram.service`，运行用户为 `hermes`。先备份现有配置。该项目不含 Hermes 本体、机器人凭据或运营数据。

在 `/home/hermes/.hermes/.env` 配置以下变量。管理员白名单必须是单个数字 ID，切勿开启 Hermes 全员访问。

```dotenv
TELEGRAM_BOT_TOKEN=<your-bot-token>
TELEGRAM_ALLOWED_USERS=<your-numeric-id>
TELEGRAM_ALLOW_ALL_USERS=false
STOREAPI_API_KEY=<your-provider-key>
```

将下列字段合并到现有 `config.yaml`，避免重复顶层键。将示例地址和模型 ID 换成供应商提供的值。代码读取名为 `storeapi` 的提供商，地址只填到 API 根路径。密钥通过 `key_env` 引用。更改提供商后重启Telegram 问答管理台服务。

```yaml
providers:
  storeapi:
    base_url: https://example.invalid/v1
    key_env: STOREAPI_API_KEY
    model: example-chat
    models:
      example-chat: {}
platforms:
  telegram:
    extra:
      base_url: http://127.0.0.1:9136
      base_file_url: https://api.telegram.org/file/bot
```

## 安装和测试

在项目目录执行。测试使用临时数据库和模拟回复，不发送 Telegram 消息。

```sh
sudo apt-get install python3-requests python3-yaml python3-dotenv
/usr/bin/python3 test_mai.py
sudo bash deploy/install.sh
```

首次部署保持 `PUBLIC=no`，检查管理员私聊和服务日志。代理会阻止网关重新注册公共菜单。已有公共命令需在 Telegram BotFather 中清除，或使用 Bot API 按作用域清除并单独设置管理员菜单。确认第三方模型可用且费用可控后，将 `/etc/maimai.conf` 中的 `PUBLIC` 改为 `yes` 并执行 `sudo systemctl restart maimai`。

## 管理入口

从受信任的单用户电脑运行以下命令，使用有权连接私有套接字的 SSH 账号。替换示例主机，保持终端打开。

```sh
ssh -NT -o ExitOnForwardFailure=yes -L 127.0.0.1:9135:/run/maimai/admin.sock user@your-server
```

在同一台电脑访问 http://127.0.0.1:9135/ 。首次访问时创建管理员账号，使用至少 6 位的独立密码。首次设置完成后注册关闭。管理员会话最长 8 小时，服务重启后重新登录。请使用可信单用户电脑，首次设置期间不要共享本机隧道。

### 宝塔反代

在同机的宝塔上创建 HTTPS 站点，反代目标填写 `http://127.0.0.1:9137`，保留请求路径和原始 Host，禁用缓存。可参考 [Nginx 示例](deploy/nginx.example)。部署脚本不询问域名，也不会改动现有宝塔站点。请勿反代 Telegram 转发端口 9136。

将安装终端显示的专属路径粘贴在 HTTPS 域名后面，首次设置时还需附带终端显示的 # 和一次性凭据。请勿分享完整链接。设置成功后只使用专属路径。路径记录在 `/var/lib/maimai/admin-path`，首次设置凭据在同目录的 `setup-code` 中，使用后即删除。只使用 SSH 时可设置 `ADMIN_PROXY=no` 并重启服务。

## 操作说明

- **网站设置** 可复制当前后台地址、修改后台路径。保存后旧地址失效，所有管理员需重新登录。域名与端口由反代控制。
- **仪表盘** 显示访客、活跃人数、每日用量和 7 天或 30 天趋势。启用统计之前的日期标记为未统计。
- **用户管理** 支持按昵称、用户名、ID 搜索和封禁。点击访客行末的「⋯」可追加当日次数、指定剩余次数或恢复默认值。「重置次数」清零该访客的今日提问并撤销单独调整，保留历史消息数、封禁状态和全站用量。实际可用次数受全站剩余额度限制，单独调整在北京时间零点失效。机器人所有者不可被封禁或调整额度。
- **API 接口** 输入名称、HTTPS 根地址和 API Key，验证后从 `/models` 获取模型列表。仅添加你信任的接口。验证列表不代表所有模型都能使用 Chat Completions。
- **问答设置** 选择访客模型、空闲时间、系统提示词、身份介绍、欢迎语和限额提示。系统提示词默认提供新闻检索与核实规则，从下一条访客问题生效，可留空。切换接口、模型或身份介绍后，所有访客从下一条消息开始新会话，Telegram 客户端原有记录不受影响。
- 新增的接口密钥以明文保存在权限受限的 SQLite 数据库中，不回显到页面。请限制服务器账号访问并加密备份，不要上传运行目录。机器人和管理服务共用 hermes 系统用户，应只向受信任的管理员授予 Hermes 工具权限。

每日额度按北京时间零点重置，按提交次数统计，模型请求失败也可能计数。设为 0 暂停访客提问。网页保存后的设置存入 SQLite，优先于环境文件的初始值。更换访客模型不会更改管理员的 Hermes 配置。服务端数据库位于 `/var/lib/maimai/people.db`，请私下备份。

回退时先恢复 Telegram 原来的 API 地址并重启 Hermes 网关，再停用 maimai 服务。保持管理员白名单开启。
