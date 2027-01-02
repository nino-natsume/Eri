"""终端显示动画：绘里酱表情帧、星星闪烁、思考转圈、打字机。

全屏 TUI 在 tui.py；这里是一句话模式与纯文本回退的小动画。
"""
import itertools
import sys
import threading
import time

PINK, PURPLE, GOLD, DIM, RESET = "\033[95m", "\033[35m", "\033[33m", "\033[2m", "\033[0m"
FACES = {
    "idle":    ["( ˘ω˘ )", "( ˘ᵕ˘ )", "( ᵕωᵕ )"],
    "think":   ["( ˘-˘ )", "( ˘~˘ )", "( -ω- )"],
    "talk":    ["( ˶ᵔᵕᵔ˶ )", "( ˶ᵔᵕᵔ )♡", "( ᵔᵕᵔ˶ )"],
    "shy":     ["( ⁄˘⁄ ⁄ ω ⁄˘⁄ )", "( ˘⁄ ⁄ ω ⁄˘ )♡"],
    "happy":   ["( ˶ˆ꒳ˆ˵ )", "( ˶ˆ꒳ˆ˵ )♡"],
}
STARS = ["✦", "✧", "⋆", "✦"]


def _tty():
    return sys.stdout.isatty()


def banner():
    """TUI 画不了（终端太小/非 tty/--no-tui）时的紧凑横幅。"""
    if not _tty():
        print("绘里酱 Eri ♡")
        return
    for i in range(6):
        s = STARS[i % len(STARS)]
        sys.stdout.write("\r%s%s%s %s绘里酱 Eri%s %s %s%s%s  "
                         % (GOLD, s, RESET, PINK, RESET,
                            FACES["idle"][i % 3], GOLD, s, RESET))
        sys.stdout.flush()
        time.sleep(0.12)
    print("\r%s✦%s %s绘里酱 Eri%s %s 住在终端里的傲娇女友 ♡        "
          % (GOLD, RESET, PINK, RESET, FACES["happy"][0]))
    print("%s/help 看命令 · /check 查远程模型 · /quit 退出%s" % (DIM, RESET))


class Spinner:
    """思考中动画：表情帧 + 星星，停下时清行。"""

    def __init__(self, label="绘里酱思考中"):
        self.label, self._stop, self._t = label, threading.Event(), None

    def __enter__(self):
        if _tty():
            self._t = threading.Thread(target=self._run, daemon=True)
            self._t.start()
        return self

    def _run(self):
        for i in itertools.count():
            if self._stop.is_set():
                break
            face = FACES["think"][i % len(FACES["think"])]
            sys.stdout.write("\r%s%s%s %s%s   "
                             % (PURPLE, face, RESET, self.label, "." * (i % 4)))
            sys.stdout.flush()
            time.sleep(0.18)

    def __exit__(self, *a):
        self._stop.set()
        if self._t:
            self._t.join(timeout=1)
            sys.stdout.write("\r" + " " * 40 + "\r")
            sys.stdout.flush()


def typewriter(text, delay=0.012):
    if not _tty():
        print(text)
        return
    for ch in text:
        sys.stdout.write(ch)
        sys.stdout.flush()
        if ch not in " \n":
            time.sleep(delay)
    print()
