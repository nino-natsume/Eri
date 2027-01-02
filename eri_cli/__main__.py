"""Eri 命令行交互：eri [一句话] | eri（全屏 TUI）| eri --check

对话模型走远程服务（opencode 免费档），用户机器上只跑这个零依赖的
Python 客户端，不需要在本机部署任何模型或服务。原 TTS 功能已移除。
"""
import argparse
import json
import os
import re
import sys
import threading
import uuid
from pathlib import Path

from . import anim, chat, tui
from .persona import MODES, system_prompt

HOME = Path(os.environ.get("ERI_HOME", Path.home() / ".eri"))
HISTORY = HOME / "history.json"


def _setup_terminal():
    """Windows 上开 VT 转义 + UTF-8 输出；其它平台只调编码。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    if sys.platform == "win32":
        try:
            import ctypes
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.GetStdHandle(-11)
            mode = ctypes.c_ulong()
            if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                kernel32.SetConsoleMode(handle, mode.value | 0x0004)
        except Exception:
            pass


def load_history():
    try:
        return json.loads(HISTORY.read_text(encoding="utf-8"))[-40:]
    except Exception:
        return []


def save_history(msgs):
    try:
        HOME.mkdir(parents=True, exist_ok=True)
        HISTORY.write_text(json.dumps(msgs[-40:], ensure_ascii=False, indent=1),
                           encoding="utf-8")
    except OSError:
        pass  # 历史存不下不耽误聊天（只读目录/权限等）


def split_jp(text):
    """兼容旧回复格式：剥掉末尾的【JP】朗读稿行（TTS 已移除，只显示正文）。"""
    m = re.search(r"【JP】(.+)$", text, re.S)
    if m:
        return text[:m.start()].rstrip(), m.group(1).strip()
    return text.strip(), None


def one_turn(history, user_text, mode, seed, model=None):
    msgs = [{"role": "system", "content": system_prompt(mode)}] + history + \
           [{"role": "user", "content": user_text}]
    with anim.Spinner():
        raw, used_model = chat.stream_chat(msgs, model=model, seed=seed)
    reply, _jp = split_jp(raw)
    print("%s绘里酱%s %s " % (anim.PINK, anim.RESET, anim.FACES["talk"][0]), end="")
    anim.typewriter(reply)
    history += [{"role": "user", "content": user_text},
                {"role": "assistant", "content": reply}]
    save_history(history)
    return used_model


HELP = """/mode tsundere|sweet|work|comfort  切模式
/model <id> 钉模型（/model auto 恢复远程免费轮换）
/check 查远程对话模型连通性  /clear 清记忆  /quit 退出
（原语音/TTS 功能已移除，/voice 不再可用）"""


def run_check(probe=False):
    """查远程对话模型在当前机器上能不能用。

    默认只拉模型目录（不耗额度）；probe=True 再发一句极短对话实测
    当前网络 IP 的免费额度是否可用（会耗一点额度）。"""
    print("Python %s · %s" % (sys.version.split()[0], sys.platform))
    print("对话服务（远程）：%s" % chat.BASE)
    ok, models, error = chat.check()
    if ok:
        print("目录连通 ✓ 免费模型 %d 个：%s" % (len(models), "、".join(models[:6])))
        if probe:
            try:
                _text, used = chat.stream_chat(
                    [{"role": "user", "content": "hi"}], seed="eri-check",
                    timeout=60, max_tokens=8)
                print("实测对话 ✓（%s）当前网络的免费额度可用" % used)
            except chat.ChatError as e:
                print("实测对话 ✗ %s" % e)
                return 1
        else:
            print("免费额度按当前网络 IP 算，实测可用性跑 eri --check --probe")
        print("本机不需要跑任何模型服务，直接 eri 就能聊 ♡")
        return 0
    print("连不上 ✗ %s" % error)
    print("检查网络/代理；或设 OPENCODE_API_KEY、ERI_MODEL 换模型，"
          "ERI_CHAT_BASE 换同格式的远程服务。")
    return 1


def main(argv=None):
    _setup_terminal()
    ap = argparse.ArgumentParser(prog="eri", description="绘里酱 Eri — 终端里的傲娇女友")
    ap.add_argument("text", nargs="*", help="一句话模式：说完就走")
    ap.add_argument("--mode", default="tsundere", choices=list(MODES))
    ap.add_argument("--model", default=None, help="钉死对话模型（默认远程免费轮换）")
    ap.add_argument("--no-splash", action="store_true", help="不用 TUI，旧横幅+REPL")
    ap.add_argument("--no-tui", action="store_true", help="同 --no-splash")
    ap.add_argument("--check", action="store_true", help="查远程对话模型连通性后退出")
    ap.add_argument("--probe", action="store_true", help="配合 --check：发一句极短对话实测免费额度")
    # 旧参数保留占位，避免旧命令直接报错；TTS 已移除
    ap.add_argument("--no-voice", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--say", metavar="JP", help=argparse.SUPPRESS)
    a = ap.parse_args(argv)

    if a.say:
        print("语音/TTS 功能已移除，现在只打字聊天哦。")
        return 2
    if a.check:
        return run_check(probe=a.probe)

    seed = uuid.uuid4().hex
    history = load_history()
    if a.text:
        try:
            one_turn(history, " ".join(a.text), a.mode, seed, a.model)
        except chat.ChatError as e:
            print("呜……对话模型没接通：%s" % e)
            return 1
        return 0

    mode, model = a.mode, a.model
    if not (a.no_splash or a.no_tui or os.environ.get("ERI_NO_SPLASH") == "1"):
        # TUI 期间后台探测远程模型，状态行实时刷新（不阻塞界面）
        probe = {}

        def _probe():
            probe["result"] = chat.check()

        threading.Thread(target=_probe, daemon=True).start()

        def model_label(pinned):
            if pinned or os.environ.get("ERI_MODEL"):
                return pinned or os.environ["ERI_MODEL"]
            result = probe.get("result")
            if result and result[0] and result[1]:
                return result[1][0]
            return "远程免费轮换"

        home = str(Path.home())
        cwd = os.getcwd()
        workspace = "~" + cwd[len(home):] if cwd.startswith(home) else cwd
        rc = tui.run_tui(history, mode=mode, model=model, seed=seed,
                         save_history=save_history,
                         clean_reply=lambda t: split_jp(t)[0],
                         model_label_fn=model_label, workspace=workspace)
        if rc is not None:
            print("ばーーか♡ 下次也要来找我哦")
            return rc
    anim.banner()
    return run_repl(history, mode, model, seed)


def run_repl(history, mode, model, seed):
    """旧行为：横幅之后的普通 REPL（--no-tui/--no-splash/终端太小）。"""
    while True:
        try:
            line = input("%s你%s > " % (anim.PURPLE, anim.RESET)).strip()
        except (EOFError, KeyboardInterrupt):
            print("\nばーーか♡ 下次也要来找我哦")
            return 0
        if not line:
            continue
        if line in ("/quit", "/exit", "exit", "quit"):
            print("ばーーか♡ 下次也要来找我哦")
            return 0
        if line == "/help":
            print(HELP)
            continue
        if line == "/voice":
            print("语音/TTS 功能已移除，现在只打字聊天哦。")
            continue
        if line == "/check":
            run_check()
            continue
        if line.startswith("/mode"):
            m = line.split()[-1]
            if m in MODES:
                mode = m
                print("模式：%s（%s）" % (m, MODES[m]))
            else:
                print("模式只有：" + "/".join(MODES))
            continue
        if line.startswith("/model"):
            m = line.split()[-1]
            model = None if m == "auto" else m
            print("模型：%s" % (model or "远程免费轮换"))
            continue
        if line == "/clear":
            history = []
            save_history(history)
            print("记忆清掉了……别误会！不是想忘掉你")
            continue
        try:
            used = one_turn(history, line, mode, seed, model)
            print("%s（%s）%s" % (anim.DIM, used, anim.RESET))
        except chat.ChatError as e:
            print("呜……对话模型没接通：%s" % e)


if __name__ == "__main__":
    sys.exit(main())
