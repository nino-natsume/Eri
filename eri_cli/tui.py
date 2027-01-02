"""全屏 TUI：新会话页 + 对话页（版式参考 shorin 的 Miyu TUI，只借版式）。

透明底不铺背景色（透出终端自己的底色，NO_COLOR 时无色）。帧渲染是
纯函数：render_frame(state, cols, rows) 出 span 行（字符+颜色），
终端绘制、离线测试、截图脚本共用同一帧。主体是粉紫渐变大字 Eri
（逐个弹入/光泽/星星/浮动，i 的点是金星），不画字符画人物。
终端太小（<56 列或 <14 行）或非 tty 时 run_tui 返回 None，
调用方退回旧横幅+REPL。
"""
import math
import os
import queue
import re
import shutil
import sys
import threading
import time
import unicodedata

from . import chat
from .persona import MODES, system_prompt

# ---------- 样式：(前景 RGB 或 None=终端默认, 粗体, 暗淡) ----------
DEFAULT = (None, False, False)
TEXT = ((232, 232, 238), False, False)
DIM = ((140, 140, 152), False, True)
FAINT = ((105, 105, 118), False, True)
PINK = ((244, 114, 182), False, False)
PINK_B = ((249, 168, 212), True, False)
PURPLE = ((192, 132, 252), False, False)
PURPLE_B = ((216, 180, 254), True, False)
GOLD = ((250, 204, 21), False, False)
BORDER = ((125, 125, 140), False, False)
BOLD = ((232, 232, 238), True, False)

MODE_ZH = {"tsundere": "傲娇", "sweet": "甜", "work": "工作", "comfort": "安慰"}
PLACEHOLDERS = ["Tab 切模式，直接打字就能聊♡",
                "输入 / 看命令，Enter 发送",
                "想说什么就直说嘛……我又不是不会答应……"]
COMMANDS = [("/mode", "切模式 tsundere|sweet|work|comfort"),
            ("/model", "钉模型（/model auto 恢复免费轮换）"),
            ("/check", "查远程模型连通性"),
            ("/clear", "清记忆，回到新会话页"),
            ("/help", "看命令与快捷键"),
            ("/quit", "退出")]
HELP_TUI = ("命令：/mode 切模式 · /model 钉模型 · /check 查连通 · "
            "/clear 清记忆 · /help 帮助 · /quit 退出\n"
            "快捷键：Tab 切模式 · 输入 / 补全命令（上下选、Enter/Tab 补全、Esc 关）· "
            "上下翻输入历史 · PgUp/PgDn 滚动 · Ctrl+End 回底 · "
            "Ctrl+U/K/W/A/E 编辑 · Ctrl+C 忙时取消/空闲退出 · Ctrl+D 空输入退出")

# ---------- 大字 Eri（自原 splash 迁入） ----------
LETTERS = {
    "E": ["111111", "100000", "100000", "111110", "100000", "100000", "111111"],
    "r": ["00000", "00000", "11110", "10000", "10000", "10000", "10000"],
    "i": ["00100", "00000", "01110", "00100", "00100", "00100", "01110"],
}
WORD = "Eri"
TEXT_ROWS = 7
TEXT_W = sum(len(LETTERS[c][0]) * 2 for c in WORD) + (len(WORD) - 1) * 2
SPARKS = [(2, 1), (TEXT_W - 4, 0), (5, 6), (TEXT_W - 7, 7)]
GRADIENT = [(249, 168, 212), (244, 150, 220), (232, 140, 235),
            (216, 140, 247), (196, 141, 253), (168, 140, 247)]


def _lighten(rgb, amount):
    return tuple(min(255, int(c + (255 - c) * amount)) for c in rgb)


def _gradient(x):
    pos = x / max(1, TEXT_W - 1) * (len(GRADIENT) - 1)
    lo = int(pos)
    hi = min(len(GRADIENT) - 1, lo + 1)
    frac = pos - lo
    return tuple(int(GRADIENT[lo][i] + (GRADIENT[hi][i] - GRADIENT[lo][i]) * frac)
                 for i in range(3))


def big_spans(frame=0, reveal=1.0, shimmer=None, wave=0.0):
    """大字 Eri 的 span 行。reveal 逐个弹入，wave 浮动，shimmer 光泽带。"""
    lines = []
    for ty in range(TEXT_ROWS + 1):  # 多一行给浮动留位
        cells = {}
        x = 0
        for li, ch in enumerate(WORD):
            glyph = LETTERS[ch]
            appear = li / len(WORD)
            if reveal > appear:
                bounce = 1 if reveal < appear + 0.18 else 0
                float_off = 1 if math.sin(wave + li * 1.1) > 0.55 else 0
                off = bounce + float_off
                for gy, row in enumerate(glyph):
                    for gx, bit in enumerate(row):
                        if bit == "1":
                            cells[(x + gx * 2, gy + 1 - off)] = (x + gx * 2, ch, gy)
            x += len(glyph[0]) * 2 + 2
        spans, cur, buf = [], None, ""
        for cx in range(TEXT_W):
            cell = cells.get((cx, ty)) or cells.get((cx - 1, ty))
            spark = (cx, ty) in SPARKS and (frame + SPARKS.index((cx, ty))) % 4 < 2
            if cell is None and not spark:
                style, char = DEFAULT, " "
            elif spark and cell is None:
                style, char = GOLD, "✦"
            elif cell[1] == "i" and cell[2] == 0:
                style, char = GOLD, "█"  # i 的点是金星色
            else:
                rgb = _gradient(cell[0])
                if shimmer is not None and abs(cx - shimmer) <= 3:
                    rgb = _lighten(rgb, 0.5)
                style, char = (rgb, False, False), "█"
            if style != cur:
                if buf:
                    spans.append((buf, cur))
                cur, buf = style, char
            else:
                buf += char
        if buf:
            spans.append((buf, cur))
        lines.append(spans)
    return lines


def _ansi_of(style, no_color):
    if no_color:
        return ""
    rgb, bold, dim = style
    codes = []
    if bold:
        codes.append("1")
    if dim:
        codes.append("2")
    if rgb:
        codes.append("38;2;%d;%d;%dm" % rgb)
    return "\033[" + ";".join(codes) + "m" if codes else ""


def spans_ansi(spans, no_color=False):
    out = []
    for text, style in spans:
        code = _ansi_of(style, no_color)
        out.append(code + text + ("\033[0m" if code else ""))
    return "".join(out)


def render_text(frame=0, reveal=1.0, shimmer=None, wave=0.0):
    """大字 Eri 的 ANSI 行（透明底，绝不铺背景色）。"""
    no_color = bool(os.environ.get("NO_COLOR"))
    return [spans_ansi(s, no_color).rstrip() for s in
            big_spans(frame, reveal, shimmer, wave)]


# ---------- 宽度与换行（CJK 宽字不切） ----------
def char_width(c):
    if unicodedata.combining(c):
        return 0
    return 2 if unicodedata.east_asian_width(c) in "WF" else 1


def text_width(text):
    return sum(char_width(c) for c in text)


def truncate(text, width):
    if text_width(text) <= width:
        return text
    out, w = "", 0
    for c in text:
        if w + char_width(c) > width - 1:
            break
        out += c
        w += char_width(c)
    return out + "…"


def wrap_spans(spans, width):
    """把 span 串按显示宽度换行，宽字整字落到下一行。"""
    if width < 1:
        width = 1
    lines, cur, cur_w = [], [], 0
    for text, style in spans:
        for c in text:
            if c == "\n":
                lines.append(cur)
                cur, cur_w = [], 0
                continue
            w = char_width(c)
            if cur_w + w > width and cur:
                lines.append(cur)
                cur, cur_w = [], 0
                if c == " ":
                    continue
            if cur and cur[-1][1] == style:
                cur[-1] = (cur[-1][0] + c, style)
            else:
                cur.append((c, style))
            cur_w += w
    lines.append(cur)
    return lines


def wrap_text(text, width):
    return ["".join(t for t, _ in line)
            for line in wrap_spans([(text, DEFAULT)], width)]


# ---------- 帧画布 ----------
class Frame:
    def __init__(self, rows_spans, cols, cursor=None, total_lines=0):
        self.rows = rows_spans
        self.cols = cols
        self.cursor = cursor  # (x, y) 0 起，或 None 隐藏
        self.total_lines = total_lines

    def text(self):
        return "\n".join("".join(t for t, _ in row).rstrip()
                         for row in self.rows)

    def ansi_lines(self, no_color=False):
        return [spans_ansi(row, no_color) for row in self.rows]


class _Canvas:
    def __init__(self, cols, rows):
        self.cols, self.rows = cols, rows
        self.cells = [[(" ", DEFAULT)] * cols for _ in range(rows)]

    def put(self, x, y, text, style=DEFAULT, max_x=None):
        if not (0 <= y < self.rows):
            return x
        limit = self.cols if max_x is None else min(self.cols, max_x)
        for c in text:
            w = char_width(c)
            if w == 0:
                continue
            if x + w > limit:
                break
            if x >= 0:
                self.cells[y][x] = (c, style)
                if w == 2 and x + 1 < self.cols:
                    self.cells[y][x + 1] = ("", style)  # 宽字占位格
            x += w
        return x

    def put_spans(self, x, y, spans, max_x=None):
        for text, style in spans:
            x = self.put(x, y, text, style, max_x)
        return x

    def frame(self, cursor=None, total_lines=0):
        rows = []
        for row in self.cells:
            spans, cur, buf = [], None, ""
            for char, style in row:
                if style != cur:
                    if buf:
                        spans.append((buf, cur))
                    cur, buf = style, char
                else:
                    buf += char
            if buf:
                spans.append((buf, cur))
            rows.append(spans)
        return Frame(rows, self.cols, cursor, total_lines)


# ---------- 输入编辑 ----------
class InputState:
    def __init__(self, text=""):
        self.text, self.cursor = text, len(text)
        self.history, self._hist_idx, self._draft = [], None, ""

    def insert(self, s):
        self.text = self.text[:self.cursor] + s + self.text[self.cursor:]
        self.cursor += len(s)
        self._hist_idx = None

    def backspace(self):
        if self.cursor > 0:
            self.text = self.text[:self.cursor - 1] + self.text[self.cursor:]
            self.cursor -= 1

    def delete(self):
        self.text = self.text[:self.cursor] + self.text[self.cursor + 1:]

    def left(self):
        self.cursor = max(0, self.cursor - 1)

    def right(self):
        self.cursor = min(len(self.text), self.cursor + 1)

    def home(self):
        self.cursor = 0

    def end(self):
        self.cursor = len(self.text)

    def ctrl_u(self):  # 删光标前全部
        self.text, self.cursor = self.text[self.cursor:], 0

    def ctrl_k(self):  # 删光标后全部
        self.text = self.text[:self.cursor]

    def ctrl_w(self):  # 删光标前一个词
        i = self.cursor
        while i > 0 and self.text[i - 1] == " ":
            i -= 1
        while i > 0 and self.text[i - 1] != " ":
            i -= 1
        self.text = self.text[:i] + self.text[self.cursor:]
        self.cursor = i

    def word_left(self):
        i = self.cursor
        while i > 0 and self.text[i - 1] == " ":
            i -= 1
        while i > 0 and self.text[i - 1] != " ":
            i -= 1
        self.cursor = i

    def word_right(self):
        i, n = self.cursor, len(self.text)
        while i < n and self.text[i] == " ":
            i += 1
        while i < n and self.text[i] != " ":
            i += 1
        self.cursor = i

    def push_history(self, line):
        if line and (not self.history or self.history[-1] != line):
            self.history.append(line)
        self._hist_idx = None

    def history_up(self):
        if not self.history:
            return False
        if self._hist_idx is None:
            self._draft, self._hist_idx = self.text, len(self.history) - 1
        elif self._hist_idx > 0:
            self._hist_idx -= 1
        else:
            return False
        self.text = self.history[self._hist_idx]
        self.cursor = len(self.text)
        return True

    def history_down(self):
        if self._hist_idx is None:
            return False
        if self._hist_idx < len(self.history) - 1:
            self._hist_idx += 1
            self.text = self.history[self._hist_idx]
        else:
            self._hist_idx, self.text = None, self._draft
        self.cursor = len(self.text)
        return True

    def clear(self):
        self.text, self.cursor, self._hist_idx = "", 0, None


def complete_commands(text):
    """输入 / 时的命令补全候选（已带空格/参数时不再补全）。"""
    if not text.startswith("/") or " " in text:
        return []
    return [(name, desc) for name, desc in COMMANDS if name.startswith(text)]


# ---------- 状态 ----------
class AppState:
    def __init__(self, messages=None, mode="tsundere",
                 model_label="远程免费轮换", memory_count=0, workspace="~"):
        self.messages = messages or []  # {role, content, meta?}
        self.mode = mode
        self.model_label = model_label
        self.memory_count = memory_count
        self.workspace = workspace
        self.input = InputState()
        self.busy = False
        self.busy_elapsed = 0.0
        self.stream_text = ""
        self.scroll = 0  # 离底部行数，0=贴底
        self.tick = 0
        self.elapsed = 0.0  # 本次会话秒数
        self.reveal = 1.0
        self.placeholder = PLACEHOLDERS[0]
        self.notice = ""
        self.completion_sel = 0
        self.completion_off = False
        self.turns = 0

    @property
    def is_home(self):
        return not self.messages and not self.busy


def fmt_duration(sec):
    sec = int(sec)
    if sec < 60:
        return "%ds" % sec
    if sec < 3600:
        return "%dm %02ds" % (sec // 60, sec % 60)
    return "%dh %02dm" % (sec // 3600, (sec % 3600) // 60)


# ---------- 消息排版（轻量 markdown） ----------
_INLINE = re.compile(r"(\*\*.+?\*\*|`.+?`|(?<!\*)\*[^*\n]+?\*(?!\*))")


def _inline_spans(text, base=TEXT):
    spans = []
    for part in _INLINE.split(text):
        if not part:
            continue
        if part.startswith("**") and part.endswith("**") and len(part) > 4:
            spans.append((part[2:-2], BOLD))
        elif part.startswith("`") and part.endswith("`") and len(part) > 2:
            spans.append((part[1:-1], GOLD))
        elif part.startswith("*") and part.endswith("*") and len(part) > 2:
            spans.append((part[1:-1], PURPLE))
        else:
            spans.append((part, base))
    return spans


def message_lines(msg, width):
    """一条消息排成 span 行：用户粉色左竖条，助手纯正文，代码块 dim 竖条。"""
    role, content = msg.get("role"), msg.get("content", "")
    inner = max(8, width - 2)
    lines = []
    if role == "user":
        for para in content.split("\n"):
            for line in wrap_spans([(para, TEXT)], inner):
                lines.append([("│ ", PINK)] + line)
    elif role == "system":
        for para in content.split("\n"):
            for line in wrap_spans([(para, DIM)], inner):
                lines.append([("· ", FAINT)] + line)
    else:  # assistant
        in_code = False
        for raw in content.split("\n"):
            if raw.strip().startswith("```"):
                in_code = not in_code
                continue
            if in_code:
                for line in wrap_spans([(raw, DIM)], inner):
                    lines.append([("│ ", FAINT)] + line)
            elif raw.startswith("#"):
                head = raw.lstrip("#").strip()
                for line in wrap_spans([(head, PINK_B)], inner):
                    lines.append([("  ", DEFAULT)] + line)
            elif re.match(r"\s*[-*] ", raw):
                body = re.sub(r"^\s*[-*] ", "", raw)
                wrapped = wrap_spans(_inline_spans(body), inner - 2)
                for i, line in enumerate(wrapped):
                    bullet = ("• ", PINK) if i == 0 else ("  ", DEFAULT)
                    lines.append([("  ", DEFAULT), bullet] + line)
            elif raw.startswith("> "):
                for line in wrap_spans(_inline_spans(raw[2:], DIM), inner):
                    lines.append([("│ ", FAINT)] + line)
            elif raw.strip() == "":
                lines.append([])
            else:
                for line in wrap_spans(_inline_spans(raw), inner):
                    lines.append([("  ", DEFAULT)] + line)
    if msg.get("meta"):
        lines.append([("  ", DEFAULT), ("✦ " + msg["meta"], FAINT)])
    return lines


# ---------- 帧渲染 ----------
def _draw_box(cv, x, y, w, inp, placeholder):
    """圆角输入框，返回光标 (x, y)。长文本横向滚动跟随光标。"""
    cv.put(x, y, "╭" + "─" * (w - 2) + "╮", BORDER)
    cv.put(x, y + 2, "╰" + "─" * (w - 2) + "╯", BORDER)
    cv.put(x, y + 1, "│", BORDER)
    cv.put(x + w - 1, y + 1, "│", BORDER)
    cv.put(x + 2, y + 1, "›", PINK_B)
    inner_x, inner_w = x + 4, w - 6
    if not inp.text:
        cv.put(inner_x, y + 1, truncate(placeholder, inner_w), FAINT)
        return (inner_x, y + 1)
    start = 0
    while text_width(inp.text[start:inp.cursor]) > inner_w - 1 and start < inp.cursor:
        start += 1
    shown, wsum = "", 0
    for c in inp.text[start:]:
        if wsum + char_width(c) > inner_w:
            break
        shown += c
        wsum += char_width(c)
    cv.put(inner_x, y + 1, shown, TEXT)
    return (inner_x + text_width(inp.text[start:inp.cursor]), y + 1)


def _status_spans(state):
    return [("▸▸ ", PINK), (MODE_ZH.get(state.mode, state.mode) + "模式", PINK_B),
            (" · ", FAINT), (state.model_label, TEXT), (" opencode", DIM)]


def _draw_status(cv, x, y, w, state):
    right = ("✦" if state.tick % 4 < 2 else "✧") if state.busy else (
        "○" if state.memory_count == 0 else "%d/40" % state.memory_count)
    cv.put_spans(x + 2, y, _status_spans(state), max_x=x + w - text_width(right) - 3)
    cv.put(x + w - text_width(right) - 1, y, right, DIM)


def _draw_completion(cv, x, box_y, w, state):
    cands = [] if state.completion_off else complete_commands(state.input.text)
    if not cands:
        return
    sel = min(state.completion_sel, len(cands) - 1)
    h = len(cands) + 2
    y = box_y - h
    if y < 0:
        cands, h, y = cands[:max(0, box_y - 2)], box_y, 0
        if not cands:
            return
    cv.put(x, y, "╭" + "─" * (w - 2) + "╮", FAINT)
    cv.put(x, y + h - 1, "╰" + "─" * (w - 2) + "╯", FAINT)
    for i, (name, desc) in enumerate(cands):
        row = y + 1 + i
        cv.put(x, row, "│", FAINT)
        cv.put(x + w - 1, row, "│", FAINT)
        style = PINK_B if i == sel else DIM
        cv.put(x + 2, row, "›" if i == sel else " ", PINK)
        cv.put(x + 4, row, name, style, max_x=x + w - 2)
        cv.put(x + 13, row, desc, FAINT if i != sel else DIM, max_x=x + w - 2)


def _render_home(cv, state, cols, rows):
    box_w = min(72, cols - 8)
    box_x = (cols - box_w) // 2
    group_h = (TEXT_ROWS + 1) + 1 + 1 + 3 + 1 + 1  # 大字+颜文字+空行+框+状态+~
    top = max(0, (rows - group_h) // 2)
    wave = state.elapsed * 1.6
    shimmer = int((state.elapsed * 16) % 150) - 8
    if shimmer > TEXT_W + 4:
        shimmer = None
    big_x = (cols - TEXT_W) // 2
    for i, spans in enumerate(big_spans(state.tick, state.reveal, shimmer, wave)):
        cv.put_spans(big_x, top + i, spans)
    blink = state.elapsed % 3.6 > 3.38
    face = "( ˘-˘ )" if blink else "( ˘ω˘ )"
    face_spans = [("绘里酱 ", PINK_B), (face + " ", TEXT),
                  ("住在终端里的傲娇女友 ", DIM), ("♡", PINK)]
    face_w = sum(text_width(t) for t, _ in face_spans)
    cv.put_spans((cols - face_w) // 2, top + TEXT_ROWS + 1, face_spans)
    box_y = top + TEXT_ROWS + 3
    cursor = _draw_box(cv, box_x, box_y, box_w, state.input, state.placeholder)
    _draw_status(cv, box_x, box_y + 3, box_w, state)
    cv.put(box_x + 2, box_y + 4, state.notice or "~",
           PINK if state.notice else FAINT, max_x=box_x + box_w - 1)
    _draw_completion(cv, box_x, box_y, box_w, state)
    return cursor


def _render_sidebar(cv, state, x, cols, rows):
    w = cols - x
    for y in range(rows):
        cv.put(x - 1, y, "│", FAINT)
    cx, cw = x + 2, w - 4
    users = [m["content"] for m in state.messages if m.get("role") == "user"]
    title = truncate(users[0].replace("\n", " "), cw) if users else "新会话"
    y = 1
    cv.put(cx, y, title, PURPLE_B, max_x=cols - 1)
    y += 1
    cv.put(cx, y, "%s模式 · %s" % (MODE_ZH.get(state.mode, state.mode), state.mode),
           DIM, max_x=cols - 1)
    y += 2
    cv.put(cx, y, "Workspace", PURPLE_B)
    y += 1
    cv.put(cx + 1, y, truncate(state.workspace, cw - 1), DIM, max_x=cols - 1)
    y += 2
    cv.put(cx, y, "Context", PURPLE_B)
    y += 1
    cv.put(cx + 1, y, "%d / 40 条记忆" % state.memory_count, DIM, max_x=cols - 1)
    y += 1
    filled = round(min(40, state.memory_count) / 40 * 12)
    cv.put(cx + 1, y, "■" * filled, PINK)
    cv.put(cx + 1 + filled, y, "□" * (12 - filled), FAINT)
    y += 2
    cv.put(cx, y, "本次", PURPLE_B)
    y += 1
    cv.put(cx + 1, y, "%d 轮 · %s" % (state.turns, fmt_duration(state.elapsed)),
           DIM, max_x=cols - 1)
    y += 2
    cv.put(cx, y, "最近提问", PURPLE_B)
    y += 1
    for i, q in enumerate(users[-8:]):
        last = i == len(users[-8:]) - 1
        cv.put(cx, y, "›" if last else " ", PINK)
        cv.put(cx + 2, y, truncate(q.replace("\n", " "), cw - 2),
               PINK_B if last else DIM, max_x=cols - 1)
        y += 1
        if y >= rows - 1:
            break


def _render_chat(cv, state, cols, rows):
    sidebar_w = 34 if cols >= 110 else 0
    main_w = cols - sidebar_w - (1 if sidebar_w else 0)
    box_x, box_w = 2, main_w - 4
    box_y, status_y = rows - 4, rows - 1
    msg_x, msg_w = 4, main_w - 8
    view_h = box_y - 1  # 消息区行数（框上方留一行给 jump/notice）
    all_lines = []
    for msg in state.messages:
        if all_lines:
            all_lines.append([])
        all_lines.extend(message_lines(msg, msg_w))
    if state.busy:
        if all_lines:
            all_lines.append([])
        if state.stream_text:
            all_lines.extend(message_lines(
                {"role": "assistant", "content": state.stream_text}, msg_w))
            all_lines.append([("  ", DEFAULT), ("▌", PINK)])
        else:
            all_lines.append([("  ", DEFAULT),
                              ("✳ 思考中 · %.1fs" % state.busy_elapsed, DIM)])
    total = len(all_lines)
    offset = max(0, min(state.scroll, max(0, total - view_h)))
    end = total - offset
    start = max(0, end - view_h)
    y = 1 if total - start < view_h else 0  # 不满屏时顶部留一格呼吸
    for line in all_lines[start:end]:
        if y >= view_h:
            break
        cv.put_spans(msg_x, y, line, max_x=msg_x + msg_w)
        y += 1
    if offset > 0:
        hint = "Jump to bottom (Ctrl+End) ↓"
        cv.put(max(0, (main_w - text_width(hint)) // 2), box_y - 1, hint, DIM)
    elif state.notice:
        cv.put(box_x + 2, box_y - 1, truncate(state.notice, box_w - 4), PINK)
    cursor = _draw_box(cv, box_x, box_y, box_w, state.input, state.placeholder)
    _draw_status(cv, box_x, status_y, box_w, state)
    _draw_completion(cv, box_x, box_y, box_w, state)
    if sidebar_w:
        _render_sidebar(cv, state, main_w + 1, cols, rows)
    return cursor, total


def render_frame(state, cols, rows):
    """纯函数：一帧 span 行 + 光标位置。"""
    cv = _Canvas(cols, rows)
    if state.is_home:
        return cv.frame(cursor=_render_home(cv, state, cols, rows))
    cursor, total = _render_chat(cv, state, cols, rows)
    return cv.frame(cursor=cursor, total_lines=total)


def fits(cols, rows):
    return cols >= 56 and rows >= 14


# ---------- 逐键读取（自原 splash 迁入并扩展） ----------
class _RawKeys:
    """Unix termios / Windows msvcrt。读不到就抛错，调用方退回 REPL。"""

    def __enter__(self):
        self._win = sys.platform == "win32"
        self._buf = b""
        if self._win:
            import msvcrt  # noqa: F401 只确认可用
        else:
            import termios
            import tty
            self._fd = sys.stdin.fileno()
            self._old = termios.tcgetattr(self._fd)
            tty.setcbreak(self._fd)
            attrs = termios.tcgetattr(self._fd)
            attrs[3] &= ~termios.ISIG  # Ctrl+C 当按键读，不抛信号
            termios.tcsetattr(self._fd, termios.TCSANOW, attrs)
        return self

    def __exit__(self, *a):
        if not self._win:
            import termios
            termios.tcsetattr(self._fd, termios.TCSADRAIN, self._old)

    def read_key(self, timeout=0.05):
        """等一个按键，超时返回 None。粘贴多字逐个交回，不丢字。"""
        if self._win:
            import msvcrt
            end = time.time() + timeout
            while time.time() < end:
                if msvcrt.kbhit():
                    ch = msvcrt.getwch()
                    if ch in ("\x00", "\xe0"):
                        code = msvcrt.getwch()
                        return {"K": "left", "M": "right", "G": "home",
                                "O": "end", "S": "delete", "P": "down",
                                "H": "up", "I": "pgup", "Q": "pgdn",
                                "u": "ctrl-end", "w": "ctrl-home",
                                "s": "ctrl-left", "t": "ctrl-right"}.get(code, "")
                    if ch == "\t":
                        return "tab"
                    return ch
                time.sleep(0.01)
            return None
        import select
        if not self._buf:
            ready, _, _ = select.select([sys.stdin], [], [], timeout)
            if not ready:
                return None
            self._buf = os.read(self._fd, 4096)
            if not self._buf:
                return "\x04"
        data, self._buf = self._buf, b""
        if data.startswith(b"\x1b[") or data.startswith(b"\x1bO"):
            i = 2
            while i < len(data) and not (0x40 <= data[i] <= 0x7e):
                i += 1
            seq, self._buf = data[:i + 1], data[i + 1:]
            return {b"\x1b[D": "left", b"\x1b[C": "right", b"\x1b[H": "home",
                    b"\x1b[F": "end", b"\x1b[3~": "delete", b"\x1b[A": "up",
                    b"\x1b[B": "down", b"\x1b[Z": "shift-tab",
                    b"\x1b[5~": "pgup", b"\x1b[6~": "pgdn",
                    b"\x1b[1;5F": "ctrl-end", b"\x1b[4;5~": "ctrl-end",
                    b"\x1b[1;5H": "ctrl-home", b"\x1b[1;5D": "ctrl-left",
                    b"\x1b[1;5C": "ctrl-right",
                    b"\x1bOH": "home", b"\x1bOF": "end",
                    b"\x1bOA": "up", b"\x1bOB": "down",
                    b"\x1bOC": "right", b"\x1bOD": "left"}.get(seq, "")
        if data.startswith(b"\x1b"):
            self._buf = data[1:]
            return "esc" if len(data) == 1 else ""  # Alt 组合忽略
        if data.startswith(b"\t"):
            self._buf = data[1:]
            return "tab"
        lead = data[0]
        n = 1 if lead < 0x80 else 2 if lead < 0xE0 else 3 if lead < 0xF0 else 4
        while len(data) < n:
            more = os.read(self._fd, 64)
            if not more:
                break
            data += more
        self._buf = data[n:]
        return data[:n].decode("utf-8", "ignore")


# ---------- 主循环 ----------
def run_tui(history, mode="tsundere", model=None, seed="eri",
            save_history=None, clean_reply=None, model_label_fn=None,
            workspace="~"):
    """跑全屏 TUI。不适合画返回 None；正常退出返回 0。

    history 为可变列表（{role, content}），已有历史直接进对话页。
    忙时 Enter 忽略并提示（不排队）；Ctrl+C 忙时取消等待、丢弃结果。
    """
    if not (sys.stdout.isatty() and sys.stdin.isatty()):
        return None
    cols, rows = shutil.get_terminal_size()
    if not fits(cols, rows):
        return None
    try:
        keys = _RawKeys().__enter__()
    except Exception:
        return None

    messages = [{"role": m["role"], "content": m["content"]} for m in history]
    state = AppState(messages=messages, mode=mode,
                     memory_count=min(40, len(history)), workspace=workspace)
    state.reveal = 0.0 if state.is_home else 1.0
    events = queue.Queue()
    job = {"id": 0, "started": 0.0, "user": ""}
    started = time.time()
    notice_until = [0.0]
    out = sys.stdout
    no_color = bool(os.environ.get("NO_COLOR"))

    def notice(text, secs=3.5):
        state.notice = text
        notice_until[0] = time.time() + secs

    def system(text):
        state.messages.append({"role": "system", "content": text})
        state.scroll = 0

    def send(text):
        job["id"] += 1
        jid = job["id"]
        job["started"], job["user"] = time.time(), text
        state.messages.append({"role": "user", "content": text})
        state.turns += 1
        state.busy, state.stream_text, state.scroll = True, "", 0
        msgs = ([{"role": "system", "content": system_prompt(state.mode)}]
                + list(history) + [{"role": "user", "content": text}])
        pinned = model

        def work():
            try:
                raw, used = chat.stream_chat(
                    msgs, model=pinned, seed=seed,
                    on_token=lambda d: setattr(
                        state, "stream_text", state.stream_text + d)
                    if job["id"] == jid else None)
                events.put(("ok", jid, raw, used))
            except Exception as e:  # ChatError 或网络异常都给人话
                events.put(("err", jid, str(e), None))

        threading.Thread(target=work, daemon=True).start()

    def command(line):
        """执行斜杠命令，返回 True 表示退出。"""
        nonlocal model
        parts = line.split()
        cmd = parts[0]
        if cmd in ("/quit", "/exit"):
            return True
        if cmd == "/help":
            system(HELP_TUI)
        elif cmd == "/voice":
            notice("语音/TTS 功能已移除，现在只打字聊天哦。")
        elif cmd == "/clear":
            history.clear()
            state.messages, state.memory_count, state.scroll = [], 0, 0
            state.reveal = 1.0
            if save_history:
                save_history(history)
            notice("记忆清掉了……别误会！不是想忘掉你")
        elif cmd == "/mode":
            if len(parts) > 1 and parts[1] in MODES:
                state.mode = parts[1]
                notice("%s模式（%s）" % (MODE_ZH[state.mode], MODES[state.mode]))
            else:
                notice("模式只有：" + "/".join(MODES) + "（Tab 也能切）")
        elif cmd == "/model":
            if len(parts) > 1:
                model = None if parts[1] == "auto" else parts[1]
                notice("模型：%s" % (model or "远程免费轮换"))
            else:
                notice("模型：%s（/model <id> 钉，/model auto 轮换）"
                       % (model or "远程免费轮换"))
        elif cmd == "/check":
            notice("正在查远程模型…")

            def probe():
                ok, models, error = chat.check()
                if ok:
                    system("目录连通 ✓ 免费模型 %d 个：%s"
                           % (len(models), "、".join(models[:6])))
                else:
                    system("连不上 ✗ %s（检查网络/代理，或设 OPENCODE_API_KEY）"
                           % error)
            threading.Thread(target=probe, daemon=True).start()
        else:
            notice("没有这个命令，/help 看看？")
        return False

    def submit():
        line = state.input.text.strip()
        if not line:
            return False
        if state.busy:
            notice("还在想呢，等我回完这句♡（Ctrl+C 可取消）")
            return False
        state.input.push_history(line)
        state.input.clear()
        state.completion_off = False
        if line.startswith("/") or line in ("exit", "quit"):
            return command("/quit" if line in ("exit", "quit") else line)
        send(line)
        return False

    prev_total, prev_frame = 0, None
    try:
        out.write("\033[?1049h\033[2J")  # alternate screen，透明底不铺色
        out.flush()
        while True:
            # 后台事件（回复完成/出错）
            try:
                while True:
                    kind, jid, payload, used = events.get_nowait()
                    if jid != job["id"] or not state.busy:
                        continue
                    state.busy = False
                    if kind == "ok":
                        reply = clean_reply(payload) if clean_reply else payload.strip()
                        elapsed = time.time() - job["started"]
                        state.messages.append(
                            {"role": "assistant", "content": reply,
                             "meta": "%s · %.1fs" % (used, elapsed)})
                        history.extend(
                            [{"role": "user", "content": job["user"]},
                             {"role": "assistant", "content": reply}])
                        del history[:-40]
                        state.memory_count = min(40, len(history))
                        if save_history:
                            save_history(history)
                    else:
                        system("呜……对话模型没接通：%s" % payload)
                    state.stream_text = ""
            except queue.Empty:
                pass

            now = time.time()
            state.elapsed = now - started
            state.tick += 1
            state.reveal = min(1.0, state.elapsed / 0.7) if state.is_home else 1.0
            state.placeholder = PLACEHOLDERS[int(state.elapsed // 4) % len(PLACEHOLDERS)]
            state.busy_elapsed = now - job["started"] if state.busy else 0.0
            if state.notice and now > notice_until[0]:
                state.notice = ""
            if model_label_fn:
                state.model_label = model_label_fn(model)
            elif model:
                state.model_label = model

            cols, rows = shutil.get_terminal_size()
            if fits(cols, rows):
                frame = render_frame(state, cols, rows)
                if state.scroll > 0 and frame.total_lines > prev_total:
                    state.scroll += frame.total_lines - prev_total
                    frame = render_frame(state, cols, rows)
                prev_total = frame.total_lines
                lines = frame.ansi_lines(no_color)
                sig = (tuple(lines), frame.cursor, cols, rows)
                if sig != prev_frame:
                    prev_frame = sig
                    buf = []
                    for i, line in enumerate(lines):
                        buf.append("\033[%d;1H%s\033[K" % (i + 1, line))
                    if frame.cursor:
                        buf.append("\033[?25h\033[%d;%dH"
                                   % (frame.cursor[1] + 1, frame.cursor[0] + 1))
                    else:
                        buf.append("\033[?25l")
                    out.write("".join(buf))
                    out.flush()

            try:
                key = keys.read_key(timeout=0.05)
            except KeyboardInterrupt:
                key = "\x03"
            if key is None or key == "":
                continue
            inp = state.input
            cands = [] if state.completion_off else complete_commands(inp.text)
            if key == "\x03":  # Ctrl+C
                if state.busy:
                    job["id"] += 1  # 结果回来也丢弃
                    state.busy, state.stream_text = False, ""
                    notice("好啦，取消了……才不是因为你催我")
                elif inp.text:
                    inp.clear()
                else:
                    return 0
            elif key == "\x04":  # Ctrl+D
                if not inp.text:
                    return 0
                inp.delete()
            elif key == "esc":
                if cands:
                    state.completion_off = True
                elif state.scroll > 0:
                    state.scroll = 0
            elif key in ("tab", "shift-tab"):
                if cands and key == "tab":
                    name = cands[min(state.completion_sel, len(cands) - 1)][0]
                    inp.text = name + (" " if name in ("/mode", "/model") else "")
                    inp.cursor = len(inp.text)
                    state.completion_sel = 0
                else:
                    names = list(MODES)
                    step = 1 if key == "tab" else -1
                    state.mode = names[(names.index(state.mode) + step) % len(names)]
                    notice("%s模式" % MODE_ZH[state.mode], secs=1.6)
            elif key in ("\r", "\n"):
                if cands and inp.text.strip() != cands[
                        min(state.completion_sel, len(cands) - 1)][0]:
                    name = cands[min(state.completion_sel, len(cands) - 1)][0]
                    inp.text = name + (" " if name in ("/mode", "/model") else "")
                    inp.cursor = len(inp.text)
                    state.completion_sel = 0
                elif submit():
                    return 0
            elif key == "up":
                if cands:
                    state.completion_sel = max(0, state.completion_sel - 1)
                else:
                    inp.history_up()
            elif key == "down":
                if cands:
                    state.completion_sel = min(len(cands) - 1,
                                               state.completion_sel + 1)
                else:
                    inp.history_down()
            elif key == "pgup":
                state.scroll += max(1, rows - 8)
            elif key == "pgdn":
                state.scroll = max(0, state.scroll - max(1, rows - 8))
            elif key == "ctrl-end":
                state.scroll = 0
            elif key == "ctrl-home":
                state.scroll = 10 ** 9
            elif key in ("\x7f", "\x08"):
                inp.backspace()
                state.completion_sel, state.completion_off = 0, False
            elif key == "delete":
                inp.delete()
            elif key == "left":
                inp.left()
            elif key == "right":
                inp.right()
            elif key == "ctrl-left":
                inp.word_left()
            elif key == "ctrl-right":
                inp.word_right()
            elif key in ("home", "\x01"):
                inp.home()
            elif key in ("end", "\x05"):
                inp.end()
            elif key == "\x15":
                inp.ctrl_u()
            elif key == "\x0b":
                inp.ctrl_k()
            elif key == "\x17":
                inp.ctrl_w()
            elif len(key) == 1 and key >= " ":
                inp.insert(key)
                state.completion_sel, state.completion_off = 0, False
    finally:
        out.write("\033[?25h\033[?1049l")
        out.flush()
        keys.__exit__()
