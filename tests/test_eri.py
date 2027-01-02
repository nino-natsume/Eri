import os
import re
import sys

sys.path.insert(0, ".")
from eri_cli import chat, tui
from eri_cli.__main__ import split_jp
from eri_cli.persona import system_prompt


def test_session_id_shape():
    sid = chat.session_id("eri")
    assert re.fullmatch(r"ses_[0-9a-f]{26}", sid), sid


def test_headers_free_tier():
    h = chat.headers("eri")
    assert h["User-Agent"].startswith("opencode/")
    assert h["x-opencode-client"] == "cli"
    assert h["x-opencode-session"].startswith("ses_")
    assert {t["function"]["name"] for t in chat.TOOLS} == {"read", "shell"}


def test_chat_base_is_remote_by_default():
    # 对话模型走远程服务，用户本机不跑模型
    assert chat.BASE.startswith("https://")
    assert "localhost" not in chat.BASE and "127.0.0.1" not in chat.BASE


def test_local_chat_base_refused():
    old = os.environ.pop("ERI_ALLOW_LOCAL", None)
    try:
        try:
            chat._ensure_remote("http://127.0.0.1:11434/v1")
        except chat.ChatError as e:
            assert "远程" in str(e)
        else:
            raise AssertionError("本机地址应被拒绝")
        os.environ["ERI_ALLOW_LOCAL"] = "1"
        chat._ensure_remote("http://127.0.0.1:11434/v1")  # 显式允许时不抛
    finally:
        os.environ.pop("ERI_ALLOW_LOCAL", None)
        if old is not None:
            os.environ["ERI_ALLOW_LOCAL"] = old


def test_check_reports_unreachable():
    orig = chat._catalog
    def boom(timeout=10):
        raise OSError("no network")
    chat._catalog = boom
    try:
        ok, models, error = chat.check()
    finally:
        chat._catalog = orig
    assert not ok and models == [] and "no network" in error


def test_split_jp_strips_legacy_line():
    reply, jp = split_jp("别误会！\n【JP】べ、別にあんたのためじゃないんだから！")
    assert reply == "别误会！"
    assert jp.startswith("べ、")
    assert split_jp("只有中文")[1] is None


def test_persona_adult_no_tts():
    p = system_prompt("tsundere")
    assert "成年" in p
    assert "【JP】" not in p  # TTS 已移除，不再要求朗读稿


def test_big_text_transparent_and_animated():
    lines = tui.render_text(frame=1)
    assert len(lines) == tui.TEXT_ROWS + 1
    joined = "\n".join(lines)
    assert "█" in joined  # 文字 Eri 大字，不是字符画人物
    assert "@" not in joined and "%" not in joined
    assert "\033[48;" not in joined  # 透明底：不铺背景色
    # 动画帧确实不同：字母弹入、光泽、浮动、星星
    assert tui.render_text(frame=1, reveal=0.4) != lines
    assert tui.render_text(frame=1, shimmer=10) != lines
    assert tui.render_text(frame=1, wave=2.0) != lines
    assert tui.render_text(frame=3) != lines


def _chat_state():
    msgs = [{"role": "user", "content": "今天好累"},
            {"role": "assistant", "content": "慢慢来，**我陪你**♡",
             "meta": "big-pickle · 2.3s"}]
    state = tui.AppState(messages=msgs, model_label="big-pickle",
                         memory_count=2, workspace="~")
    state.turns, state.elapsed = 1, 65
    return state


def test_home_frame():
    state = tui.AppState()
    text = tui.render_frame(state, 150, 42).text()
    assert "█" in text and "绘里酱" in text and "╭" in text
    assert "▸▸ 傲娇模式 · 远程免费轮换 opencode" in text
    assert "○" in text and "\n" in text
    assert "Tab 切模式" in text  # placeholder 提示
    # 状态行下 dim 的 ~
    lines = [ln.strip() for ln in text.splitlines()]
    assert "~" in lines


def test_chat_frame_wide_sidebar():
    text = tui.render_frame(_chat_state(), 150, 42).text()
    assert "│ 今天好累" in text          # 用户粉色左竖条（文本层）
    assert "我陪你" in text and "**" not in text  # markdown 粗体已渲染
    assert "big-pickle · 2.3s" in text   # meta 行
    assert "Workspace" in text and "Context" in text and "2 / 40" in text
    assert "最近提问" in text and "› 今天好累" in text
    assert "2/40" in text                # 状态行右端记忆条数


def test_chat_frame_narrow_no_sidebar():
    text = tui.render_frame(_chat_state(), 80, 24).text()
    assert "Workspace" not in text and "最近提问" not in text
    assert "│ 今天好累" in text


def test_busy_and_scroll_hint():
    state = _chat_state()
    state.busy, state.busy_elapsed = True, 1.2
    assert "✳ 思考中 · 1.2s" in tui.render_frame(state, 100, 24).text()
    state.busy = False
    state.messages += [{"role": "user", "content": "第%d句" % i}
                       for i in range(30)]
    state.scroll = 5
    assert "Jump to bottom (Ctrl+End) ↓" in tui.render_frame(state, 100, 24).text()


def test_completion_filter():
    assert [n for n, _ in tui.complete_commands("/")] == \
        ["/mode", "/model", "/check", "/clear", "/help", "/quit"]
    assert [n for n, _ in tui.complete_commands("/mo")] == ["/mode", "/model"]
    assert tui.complete_commands("/mode ") == []
    assert tui.complete_commands("你好") == []
    state = tui.AppState()
    state.input.insert("/mo")
    text = tui.render_frame(state, 100, 24).text()
    assert "/mode" in text and "/model" in text and "/quit" not in text


def test_input_editing():
    inp = tui.InputState()
    inp.insert("你好世界")
    inp.left(); inp.left(); inp.backspace()
    assert inp.text == "你世界" and inp.cursor == 1
    inp.delete()
    assert inp.text == "你界"
    inp.home(); inp.insert("绘")
    assert inp.text == "绘你界"
    inp.ctrl_w()
    assert inp.text == "你界" and inp.cursor == 0
    inp.end(); inp.insert(" foo bar")
    inp.ctrl_w()
    assert inp.text.endswith("foo ")
    inp.ctrl_u()
    assert inp.text == "" and inp.cursor == 0
    inp.insert("abc"); inp.home(); inp.ctrl_k()
    assert inp.text == ""
    # 历史上下翻
    inp.push_history("第一句"); inp.push_history("第二句")
    inp.clear()
    assert inp.history_up() and inp.text == "第二句"
    assert inp.history_up() and inp.text == "第一句"
    assert inp.history_down() and inp.text == "第二句"
    assert inp.history_down() and inp.text == ""


def test_wide_char_wrap():
    lines = tui.wrap_text("绘里酱绘里酱绘里", 5)
    assert all(tui.text_width(ln) <= 5 for ln in lines)
    assert "".join(lines) == "绘里酱绘里酱绘里"  # 宽字不切、不丢
    lines = tui.wrap_text("ab绘cd", 3)
    assert all(tui.text_width(ln) <= 3 for ln in lines)
    assert "".join(lines) == "ab绘cd"


def test_no_color_and_fallback():
    state = tui.AppState()
    frame = tui.render_frame(state, 100, 24)
    assert "\033[" not in "\n".join(frame.ansi_lines(no_color=True))
    assert "\033[48;" not in "\n".join(frame.ansi_lines())  # 永不铺底色
    assert tui.fits(56, 14) and not tui.fits(55, 24) and not tui.fits(80, 13)
    # 测试环境不是 tty：run_tui 返回 None，调用方退回横幅+REPL
    assert tui.run_tui([]) is None


def test_one_shot_rate_limit_friendly():
    # 一句话模式遇限流应友好报错并返回 1，不甩 traceback
    import contextlib
    import io
    from eri_cli import __main__ as main_mod
    orig = chat.stream_chat
    def boom(*a, **k):
        raise chat.ChatError("远程免费模型全军覆没（可能限流，稍后再试）")
    chat.stream_chat = boom
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            rc = main_mod.main(["你好"])
    finally:
        chat.stream_chat = orig
    assert rc == 1 and "没接通" in buf.getvalue()


def test_say_removed():
    import contextlib
    import io
    from eri_cli import __main__ as main_mod
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = main_mod.main(["--say", "こんにちは"])
    assert rc == 2 and "已移除" in buf.getvalue()


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
