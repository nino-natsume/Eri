# 绘里酱 Eri ♡

住在终端里的傲娇女友。全屏 TUI 版式参考 shorin 的 Miyu：新会话页
主体居中、透明底（透出终端自己的背景），对话页左消息流、右信息栏。

![新会话页](assets/tui-home.svg)
![对话页](assets/tui-chat.svg)

**对话模型走远程服务，用户机器上只跑这个零依赖 Python 客户端，
不需要在本机部署任何模型或服务，也不需要 API key。**
原 TTS/语音功能已移除，现在只打字聊天。

## 快速开始

```bash
git clone https://github.com/nino-natsume/Eri.git
cd Eri
pipx install .        # 或 pip install --user .
eri                   # 全屏 TUI
eri 今天好累           # 一句话模式
eri --check           # 查远程对话模型在当前机器上能不能连
eri --check --probe   # 再发一句极短对话，实测当前 IP 的免费额度
eri --no-tui          # 旧行为：横幅 + 普通 REPL（--no-splash 同义）
```

零第三方依赖，Python ≥3.9 即可；不装也能 `python3 -m eri_cli`
（Windows 上是 `py -m eri_cli`）。终端小于 56 列或 14 行、或非 tty
时自动退回紧凑横幅 + REPL；`ERI_NO_SPLASH=1` 也可关掉 TUI；
`NO_COLOR=1` 无色。历史存在 `~/.eri/history.json`（最近 40 条），
有历史时打开直接进对话页。

## TUI

**新会话页**：整组上下居中——粉紫渐变大字 **Eri**（逐个弹入 →
光泽扫过、星星闪烁、字母轻轻浮动，i 的点是金星）+ 颜文字小字，
空一行，居中圆角输入框，框下状态行
`▸▸ 傲娇模式 · 远程免费轮换 opencode`（右端记忆条数），
再下一行 dim 的 `~`。placeholder 轮换提示快捷键。
开启时后台探测远程模型，状态行会刷新成实际可用的免费模型名。

**对话页**：左主栏消息流——用户消息粉色左竖条，助手纯正文
（轻量 markdown：粗体/代码/列表/代码块），等待时
`✳ 思考中 · x.xs`，回复流式实时增长，末尾 dim 的模型·用时；
底部主栏宽输入框 + 状态行。终端 ≥110 列时右侧边栏显示会话标题、
模式、Workspace、Context 记忆条（n/40 + 方块进度）、本次轮数/用时、
最近提问（当前高亮）；窄屏自动隐藏侧边栏。

忙时按 Enter 会忽略并提示（不排队）；Ctrl+C 忙时取消等待并丢弃
结果，空闲时退出（输入框有字时先清空）。

| 快捷键 | 作用 |
|---|---|
| Tab / Shift+Tab | 轮换四种模式（补全打开时 Tab 补全） |
| 输入 `/` | 命令补全：上下选、Enter/Tab 补全、Esc 关 |
| 上 / 下 | 翻输入历史（补全打开时选候选） |
| PgUp / PgDn、Ctrl+End | 滚动消息 / 回到底部 |
| 左右、Home/End、Ctrl+A/E | 移动光标 |
| 退格、Delete、Ctrl+U/K/W | 删除（前全部/后全部/前一词） |
| Ctrl+C / Ctrl+D | 忙时取消、空闲退出 / 空输入退出 |

## 对话模型：远程免费档（不在本机跑）

- 默认走 opencode Zen/Console 免费模型（`https://opencode.ai/zen/v1`），
  **不用注册、不用 API key，本机不跑模型**。
- 运行时拉远程 `/models` 目录实时筛 $0 的 chat-completions 模型
  （名单随官方轮换自动更新），限流/下线/空回复自动切下一个。
- 免费档按客户端识别（实测结论）：`User-Agent: opencode/<版本>`、
  `x-opencode-*` 头（session 前 12 位为 opencode 倒序时间编号）、
  工具面带 `shell`+`read` 占位工具、流式请求。判据不满足回
  `403 FreeTierError`；额度按 IP 算，耗尽回 `429 FreeUsageLimitError`
  （换个网络/等重置即可）。
- 有 key 也能用：`OPENCODE_API_KEY=... eri`；`ERI_MODEL=<id>` 钉模型，
  交互里 `/model <id>` / `/model auto`。
- `ERI_CHAT_BASE` 可换同格式的远程服务；指向本机地址默认拒绝
  （避免误以为要在本机跑模型），本机调试设 `ERI_ALLOW_LOCAL=1`。
- 连不上先跑 `eri --check`（只拉模型目录，不耗额度）；`eri --check --probe` 会发一句极短对话，实测当前网络 IP 的免费额度是否可用。

## 命令

| 命令 | 作用 |
|---|---|
| `/mode tsundere\|sweet\|work\|comfort` | 傲娇/甜/工作/安慰 |
| `/model <id>\|auto` | 钉模型/恢复远程免费轮换 |
| `/check` | 查远程对话模型连通性 |
| `/clear` | 清记忆（`~/.eri/history.json`，保留最近 40 条），回新会话页 |
| `/help` | 命令与快捷键 |
| `/quit` | 退出 |

环境变量：`ERI_MODEL`、`OPENCODE_API_KEY`、`ERI_CHAT_BASE`、
`ERI_ALLOW_LOCAL`、`ERI_NO_SPLASH`、`ERI_HOME`、`NO_COLOR`。

## 结构

```
eri_cli/__main__.py   命令行入口（TUI 接入/一句话/--check/旧 REPL 回退）
eri_cli/tui.py        全屏 TUI：大字 Eri、帧渲染、输入编辑、补全、侧边栏
eri_cli/chat.py       远程对话模型（免费档识别头/实时目录/轮换/连通探测）
eri_cli/persona.py    绘里酱人格与四种模式
eri_cli/anim.py       表情帧/星星/思考转圈/打字机（一句话与回退用）
assets/tui-home.svg   新会话页预览
assets/tui-chat.svg   对话页预览
tests/test_eri.py     离线测试：python3 tests/test_eri.py
```

人格源自 [nino-natsume/eri-ai](https://github.com/nino-natsume/eri-ai)；
TUI 版式参考 [Miyu](https://github.com/miyu-agent/miyu)（只借版式，
未用其代码）。绘里酱是成年人。MIT License。
