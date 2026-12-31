# Telegram对接Hermes

麦麦为同一个 Telegram 机器人提供两种私聊方式。管理员使用自己的 Hermes Agent，访客使用独立的文字问答。中文管理页可以搜索用户、封禁和解封、设置每日限额、编辑超额提示和切换访客新对话的模型。

## 运行方式

Hermes 通过本机 9136 端口轮询 Telegram。麦麦把管理员私聊转交 Hermes，访客仅调用兼容 OpenAI Chat Completions 的接口，不向访客开放 Hermes 命令或工具。群聊消息不转交。只运行一个 Telegram 轮询进程。

访客以 Telegram 数字 ID 区分。每次最多携带最近三轮上下文，30 分钟无活动后过期。发送 `/new` 或 `/start` 会重置上下文。重启服务也会清空访客上下文。封禁会停止后续回复并清除对应上下文。已提交到上游的请求可能仍会计费。

SQLite 保存账号标识、昵称、访问时间、计数、封禁状态和管理设置。访客消息正文只在内存中暂存，问答内容会发送至配置的模型服务。上线前请告知访客数据用途。管理员对话仍按 Hermes 自身设置处理。

## 部署前提

示例使用 Ubuntu 24.04、Python 3.12 和 systemd。需自行安装 Hermes Agent，示例网关服务名为 `hermes-telegram.service`，运行用户为 `hermes`。先备份现有配置。该项目不含 Hermes 本体、机器人凭据或运营数据。

在 `/home/hermes/.hermes/.env` 配置以下变量。管理员白名单必须是单个数字 ID，切勿开启 Hermes 全员访问。

```dotenv
TELEGRAM_BOT_TOKEN=<your-bot-token>
TELEGRAM_ALLOWED_USERS=<your-numeric-id>
TELEGRAM_ALLOW_ALL_USERS=false
STOREAPI_API_KEY=<your-provider-key>
```

将下列字段合并到现有 `config.yaml`，避免重复顶层键。将示例地址和模型 ID 换成供应商提供的值。代码读取名为 `storeapi` 的提供商，地址只填到 API 根路径。密钥通过 `key_env` 引用。更改提供商后重启麦麦服务。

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
sudo install -d /opt/maimai /etc/systemd/system/hermes-telegram.service.d
sudo install -m 644 maimai.py index.html /opt/maimai/
sudo install -m 644 deploy/maimai.service /etc/systemd/system/
sudo install -m 644 deploy/gateway.conf /etc/systemd/system/hermes-telegram.service.d/maimai.conf
sudo install -m 600 deploy/maimai.conf.example /etc/maimai.conf
sudo systemctl daemon-reload
sudo systemctl enable --now maimai
sudo systemctl restart hermes-telegram
```

首次部署保持 `PUBLIC=no`，检查管理员私聊和服务日志。代理会阻止网关重新注册公共菜单。已有公共命令需在 Telegram BotFather 中清除，或使用 Bot API 按作用域清除并单独设置管理员菜单。确认第三方模型可用且费用可控后，将 `/etc/maimai.conf` 中的 `PUBLIC` 改为 `yes` 并执行 `sudo systemctl restart maimai`。

## 管理入口

从受信任的单用户电脑运行以下命令，使用有权连接私有套接字的 SSH 账号。替换示例主机，保持终端打开。

```sh
ssh -NT -o ExitOnForwardFailure=yes -L 127.0.0.1:9135:/run/maimai/admin.sock user@your-server
```

在同一台电脑访问 http://127.0.0.1:9135/ 。管理页依靠 SSH 和套接字权限控制访问，没有独立登录。隧道开启期间，本机其他进程也可能访问。切勿将管理端或 9136 端口公开到网络。

每日额度按北京时间零点重置，按提交次数统计，模型请求失败也可能计数。设为 0 暂停访客提问。网页保存后的设置存入 SQLite，优先于环境文件的初始值。更换访客模型不会更改管理员的 Hermes 配置。服务端数据库位于 `/var/lib/maimai/people.db`，请私下备份。

回退时先恢复 Telegram 原来的 API 地址并重启 Hermes 网关，再停用麦麦。保持管理员白名单开启。
