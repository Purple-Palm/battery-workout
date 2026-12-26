#!/usr/bin/env python3
"""battery-workout-ui: the window of Battery Workout, drawn in the terminal in the colours of Arch Update (by Cactus).

It only shows what the service records and calls `battery-workout start | stop | set`. The cycles run in the background
and do not notice whether this window is open, hidden in the tray or closed.
    ui.py                normal use (battery-workout-app opens it in its own Konsole; any other terminal will do too)
    ui.py --self-test    draws every screen off-screen in many sizes; --text N [W H] prints screen N
"""

import bisect, glob, json, math, os, re, select, signal, subprocess, sys, termios, threading, time, tty

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
import model
from draw import *

LOG = os.environ.get("BW_LOG", "/var/log/battery-workout")
RUN = os.environ.get("BW_RUN", "/run/battery-workout")
TOOL = os.environ.get("BW_TOOL", "/usr/local/bin/battery-workout")
PREFS = os.path.expanduser("~/.config/battery-workout.json")
VISIBLE = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "battery-workout-visible")
DEFAULTS = dict(animation=1, autostart=1, notify=1)

PHASE = dict(
    charge=("Заряд", CHARGE),
    rest_first=("Выдержка", REST),
    discharge=("Разряд", DRAIN),
    rest_empty=("Выдержка", REST),
    balance=("Балансировка", LEVEL),
    rest_full=("Выдержка", REST),
    unplugged=("Питание отключено", ALONE),
    cooling=("Охлаждение", HOT),
    idle=("Обычный режим", IDLE),
)
TABS = ("Батарея", "Графики", "Циклы", "Настройки", "Журнал")
# ends that are nobody's fault
CALM = (
    "остановлено вручную",
    "все циклы пройдены",
    "выключение или перезагрузка ноутбука",
    "ноутбук перезагружен",
    # the same as earlier versions wrote them
    "ноутбук выключают или перезагружают",
    "ноутбук перезагрузили",
    "это был замер перед первой ночью",  # only in the very first log
)
SIGN = dict(
    good=("▲", GOOD),
    level=("▲", CYAN),
    up=("▲", GOOD),
    bad=("▼", BAD),
    down=("▼", BAD),
    mixed=("◆", WARN),
    flat=("■", CYAN),
    few=("◌", DIM),
)
MONTHS = "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split()
TITLE = {
    "B": ("██████╗ ", "██╔══██╗", "██████╔╝", "██╔══██╗", "██████╔╝", "╚═════╝ "),
    "A": (" █████╗ ", "██╔══██╗", "███████║", "██╔══██║", "██║  ██║", "╚═╝  ╚═╝"),
    "T": ("████████╗", "╚══██╔══╝", "   ██║   ", "   ██║   ", "   ██║   ", "   ╚═╝   "),
    "E": ("███████╗", "██╔════╝", "█████╗  ", "██╔══╝  ", "███████╗", "╚══════╝"),
    "R": ("██████╗ ", "██╔══██╗", "██████╔╝", "██╔══██╗", "██║  ██║", "╚═╝  ╚═╝"),
    "Y": ("██╗   ██╗", "╚██╗ ██╔╝", " ╚████╔╝ ", "  ╚██╔╝  ", "   ██║   ", "   ╚═╝   "),
    "W": ("██╗    ██╗", "██║    ██║", "██║ █╗ ██║", "██║███╗██║", "╚███╔███╔╝", " ╚══╝╚══╝ "),
    "O": (" ██████╗ ", "██╔═══██╗", "██║   ██║", "██║   ██║", "╚██████╔╝", " ╚═════╝ "),
    "K": ("██╗  ██╗", "██║ ██╔╝", "█████╔╝ ", "██╔═██╗ ", "██║  ██╗", "╚═╝  ╚═╝"),
    "U": ("██╗   ██╗", "██║   ██║", "██║   ██║", "██║   ██║", "╚██████╔╝", " ╚═════╝ "),
}


# ── words and numbers ──
def num(v, d=0, sign=False):
    v = round(v, d) or 0  # no "−0"
    return (f"{v:+.{d}f}" if sign and v else f"{v:.{d}f}").replace(".", ",").replace("-", "−")


def clock(sec):
    sec = max(0, int(sec))
    return (
        f"{sec // 60}:{sec % 60:02d}" if sec < 3600 else f"{sec // 3600}:{sec // 60 % 60:02d}:{sec % 60:02d}"
    )


def lasted(sec):
    m = sec / 60
    return (
        f"{num(m, 1)} мин"
        if m < 20 and round(m, 1) % 1
        else f"{m:.0f} мин" if m < 100 else f"{int(m // 60)} ч {int(m % 60):02d} мин"
    )


def about(sec):
    h, m = divmod(round(sec / 60), 60)
    return "менее минуты" if sec < 60 else f"{h} ч" if h and not m else f"{h} ч {m} мин" if h else f"{m} мин"


def plural(n, one, few, many):
    return (
        one
        if n % 10 == 1 and n % 100 != 11
        else few if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else many
    )


def day(at):
    return f"{int(at[8:10])} {MONTHS[int(at[5:7]) - 1]}"


def volts(cells, d=2):
    return " / ".join(num(v / 1000, d) for v in cells)


def wrap(text, w):
    out = [""]
    for word in text.split():
        if out[-1] and len(out[-1]) + 1 + len(word) > w:
            out.append(word)
        else:
            out[-1] += " " * bool(out[-1]) + word
    return out


def fit(text, w, rows):
    """As many whole sentences as there is room for."""
    while len(wrap(text, w)) > rows and ". " in text:
        text = text[: text.rindex(". ") + 1]
    return wrap(text, w)[:rows]


def cut(text, w):
    return text if len(text) <= w else text[: max(0, w - 1)] + "…"


# ── data ──
def load_prefs():
    try:
        with open(PREFS) as f:
            d = json.load(f)
        return {k: d[k] if type(d.get(k)) is int else v for k, v in DEFAULTS.items()}
    except (OSError, ValueError, AttributeError):
        return dict(DEFAULTS)


def save_prefs(d):
    os.makedirs(os.path.dirname(PREFS), exist_ok=True)
    with open(PREFS + ".new", "w") as f:
        json.dump(d, f)
    os.replace(PREFS + ".new", PREFS)
    autostart(d["autostart"])


def autostart(on):
    """The icon in the tray right after login."""
    p = os.path.expanduser("~/.config/autostart/battery-workout.desktop")
    text = (
        "[Desktop Entry]\nType=Application\nName=Battery"
        " Workout\nIcon=batteryworkout\nExec=battery-workout-app --tray\n"
    )
    if on and read(p) != text:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(text)
    elif not on and os.path.exists(p):
        os.remove(p)


class Data:
    """Everything the screens show, gathered in the background."""

    # two hours more than the longest chart: the count of the charge needs a rest to start from
    KEEP = 14 * 3600

    def __init__(self):
        self.live = None
        self.active = False
        self.busy = None
        self.error = ""
        self.blind = ""  # why the battery cannot be read just now
        self.toast = None
        self.points = []
        self.rows = []
        self.cycles = []
        self.curves = {}
        self.signs = model.judge([])
        self.verdict = model.verdict(self.signs)
        self.usual = {}
        self.gauge = model.Gauge()
        self.settings = {}
        self.stamp = {}
        self.version = 0
        self.watcher = None
        self.watch_at = 0
        self.want_watch = True
        self.closing = False
        self.ready = False

    def start(self):
        threading.Thread(target=self.loop, daemon=True).start()

    def loop(self):
        self.guard(self.records)
        self.guard(self.history)
        self.settings = self.ask_settings()
        while not self.closing:
            self.guard(self.poll)
            self.ready = True
            time.sleep(1)

    def guard(self, f):
        try:
            f()
        except Exception as e:
            self.error = f"{type(e).__name__}: {e}"

    def ask_settings(self):
        try:
            return json.loads(subprocess.run([TOOL, "settings"], capture_output=True, text=True).stdout)
        except (OSError, ValueError):  # the self-test runs before the tool is installed
            return {}

    def changed(self, name):
        try:
            st = os.stat(os.path.join(LOG, name))
            now = (st.st_mtime_ns, st.st_size)
        except OSError:
            now = None
        if self.stamp.get(name) == now:
            return False
        self.stamp[name] = now
        return now is not None

    def add(self, d, phase):
        if not self.points or d["t"] - self.points[-1][0] >= 4 or phase != self.points[-1][1]:
            self.points.append((
                d["t"],
                phase,
                d["cur"],
                *d["cells"],
                d["temp"],
                d["volt"],
                *self.gauge.feed(d["t"], d["cur"], d["cells"]),
            ))
        if len(self.points) > 13000:
            self.points = self.points[-11000:]

    def history(self):
        for p in model.recent(LOG, self.KEEP, time.time()):
            self.points.append(p + tuple(self.gauge.feed(p[0], p[2], p[3:-2])))

    def poll(self):
        try:
            with open(os.path.join(RUN, "state.json")) as f:
                d = json.load(f)
            fresh = time.time() - d["t"] < 60
        except (OSError, ValueError, KeyError):
            fresh = False
        if fresh:
            self.live = d
            self.active = True
            self.blind = ""
            self.add(d, d["phase"])
            if d.get("settings") and d["settings"] != self.settings:
                self.settings = d["settings"]
                self.version += 1
        else:
            if self.active:
                self.settings = self.ask_settings()
                self.version += 1
            self.active = False
            ended = self.watcher and self.watcher.poll()  # None while it reads, 0 when the cycles began
            again = not self.watcher or ended == 0 or ended and time.time() - self.watch_at > 30
            if self.want_watch and again:
                self.watch_at = time.time()
                self.watcher = subprocess.Popen(
                    ["sudo", "-n", TOOL, "watch"],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                )
                threading.Thread(target=self.follow, args=(self.watcher,), daemon=True).start()
        self.records()

    def records(self):
        if self.changed("curves.jsonl"):
            self.curves = model.curves(os.path.join(LOG, "curves.jsonl"))
            self.version += 1
        if self.changed("phases.jsonl"):
            self.rows = model.lines(os.path.join(LOG, "phases.jsonl"))
            cs = model.cycles(self.rows)
            if self.ready and len(cs) > len(self.cycles):
                self.say(
                    f"Разряд {'завершён' if cs[-1]['whole'] else 'прерван'}: {num(cs[-1]['mah'])} мА·ч за"
                    f" {lasted(cs[-1]['minutes'] * 60)}",
                    GOOD if cs[-1]["mah"] >= max(q["mah"] for q in cs) else CYAN if cs[-1]["whole"] else WARN,
                    12,
                )
            self.cycles = cs
            self.gauge.learn(cs)
            self.signs = model.judge(cs)
            self.verdict = model.verdict(self.signs)
            for p, top in (("discharge", False), ("charge", False), ("top_up", True)):
                v = sorted(
                    [
                        r["seconds"]
                        for r in self.rows
                        if r["phase"] == ("charge" if top else p)
                        and not r.get("interrupted")
                        and bool(r.get("top_up")) == top
                    ][-7:]
                )
                self.usual[p] = v[len(v) // 2] if v else None
            self.version += 1

    def follow(self, w):
        said = ""
        for line in w.stdout:
            try:
                d = json.loads(line)
            except ValueError:
                said = line.strip() or said
                continue
            self.blind = ""
            if not self.active:
                self.live = dict(d, phase="idle")
                self.add(d, "idle")
        if w.wait():
            self.blind = said or "Данные батареи недоступны"

    def say(self, text, col=TEXT, seconds=5):
        self.toast = (text, col, time.time(), seconds)

    def command(self, label, *args, after=None, done=None):
        """Runs `sudo battery-workout ...` in the background, one at a time."""
        if self.busy:
            return False
        self.busy = label
        self.error = ""

        def go():
            r = subprocess.run(
                ["sudo", "-n", TOOL, *args], capture_output=True, text=True, stdin=subprocess.DEVNULL
            )
            if r.returncode:
                self.error = (r.stderr or r.stdout).strip().split("\n")[-1][-150:] or "Команда не выполнена"
            if after:
                after()
            end = time.time() + 8
            while (
                args[0] in ("start", "stop")
                and not r.returncode
                and self.active != (args[0] == "start")
                and time.time() < end
            ):
                time.sleep(0.1)
            self.busy = None
            if done and not r.returncode:
                late = (
                    args[0] == "start" and not self.active
                )  # started, but not a single reading has come yet
                self.say(*(("Циклы не выполняются. Причина указана в журнале", WARN) if late else done))

        threading.Thread(target=go, daemon=True).start()
        return True

    def toggle(self):
        (
            self.command("Остановка…", "stop", done=("Циклы остановлены. Восстановлен обычный режим", TEXT))
            if self.active
            else self.command("Запуск…", "start", done=("Циклы запущены. Окно можно закрыть", GOOD))
        )

    def close(self):
        self.closing = True
        self.want_watch = False  # the reader of the battery ends by itself when nobody listens any more


# ── settings: key, name, allowed values, how to show, explanation; two values are a switch ──
GROUPS = (
    (
        "Циклы",
        (
            (
                "cycles",
                "Количество циклов",
                (0, 1, 2, 3, 5, 8, 10, 15, 20, 30, 50, 100, 200, 500),
                lambda v: str(v or "без ограничения"),
                "После заданного числа циклов программа остановится. Без ограничения: до остановки вручную.",
            ),
            (
                "discharge_to_mv",
                "Напряжение окончания разряда",
                tuple(range(3200, 3701, 50)),
                lambda v: f"{num(v / 1000, 2)} В",
                "По слабой ячейке под нагрузкой. После изменения новые циклы несопоставимы с прежними.",
            ),
            (
                "rest_empty_min",
                "Выдержка после разряда",
                (5, 10, 15, 20, 30, 45, 60, 90, 120),
                lambda v: about(v * 60),
                "Время без нагрузки, за которое напряжение ячеек стабилизируется.",
            ),
            (
                "balance_min",
                "Балансировка после заряда",
                (0, 30, 60, 120, 240, 480, 720),
                lambda v: about(v * 60) if v else "выключена",
                "Экспериментально: дополнительное время на заряде, чтобы уровни ячеек сблизились.",
            ),
            (
                "rest_full_min",
                "Выдержка после заряда",
                (5, 10, 15, 20, 30, 45, 60, 90, 120),
                lambda v: about(v * 60),
                "После неё измеряется фактический прирост напряжения каждой ячейки.",
            ),
            (
                "temp_max",
                "Предельная температура",
                tuple(range(30, 41)),
                lambda v: f"{v} °C",
                "При превышении циклы останавливаются. Наибольшее допустимое значение: 40 °C.",
            ),
        ),
    ),
    (
        "Фоновая работа",
        (
            (
                "resume",
                "Продолжение после перезагрузки",
                (0, 1),
                None,
                "Если ноутбук выключился во время разряда, циклы в любом случае запускаются вручную.",
            ),
            (
                "autostart",
                "Значок в области уведомлений",
                (0, 1),
                None,
                "Появляется при входе в систему. На выполнение циклов не влияет.",
            ),
            (
                "notify",
                "Уведомления",
                (0, 1),
                None,
                "Без звука: отключение питания, аварийная остановка, новая оценка состояния батареи.",
            ),
            (
                "siren",
                "Звуковой сигнал при перегреве",
                (0, 1),
                None,
                "Громкий сигнал в любое время суток. В остальных случаях программа не издаёт звуков.",
            ),
        ),
    ),
    (
        "Интерфейс",
        (
            (
                "animation",
                "Анимация",
                (0, 1),
                None,
                "Во время разряда кадры обновляются реже, чтобы не влиять на измерения.",
            ),
        ),
    ),
)
OPTIONS = [o for _, g in GROUPS for o in g]

METRICS = (
    ("mah", "Ёмкость", "мА·ч", lambda q: q["mah"], 0, "мА·ч за разряд, больше — лучше"),
    ("minutes", "Длительность", "мин", lambda q: q["minutes"], 1, "минут разряда, больше — лучше"),
    (
        "ohm",
        "Сопротивление",
        "мОм",
        lambda q: q["ohm_avg"] and q["ohm_avg"] * 1000,
        0,
        "мОм, среднее по ячейкам, меньше — лучше",
    ),
    ("spread", "Разброс", "мВ", lambda q: q["spread"], 0, "мВ между ячейками, меньше — лучше"),
    ("load", "Ток", "мА", lambda q: q["load"], 0, "мА, средний за разряд"),
    ("temp", "Температура", "°C", lambda q: q["temp"], 0, "°C, батарея при разряде"),
    ("curves", "Кривые разряда", "В", None, 2, "В, слабая ячейка под нагрузкой"),
)
VIEWS = (
    ("Напряжение ячеек", (3, 4, 5), 1000, 2, 0.015),
    ("Заряд ячеек", (8, 9, 10), 0.01, 0, 1),
    ("Ток", (2,), 1, 0, 40),
    ("Температура", (6,), 1, 0, 1),
)
SPANS = ((1800, "30 мин"), (3 * 3600, "3 ч"), (12 * 3600, "12 ч"))


class App:
    def __init__(self, data, splash=True):
        self.d = data
        self.tab = self.before = 0
        self.prefs = load_prefs()
        self.t0 = time.time() if splash else 0
        self.tab_at = 0
        self.quit = False
        self.row = 0
        self.scroll = 0
        self.metric = 0
        self.view = 0
        self.span = 1
        self.sel = 0
        self.pending = {}
        self.push = 0
        self.levels = None
        self.last = time.time()
        self.mouse = (-1, -1)
        self.hover = None
        self.key_ = None
        self.base = None
        self.cache = {}
        self.area = None
        self.art = None
        self.ramp = IDLE

    # ── a frame: a still layer, redrawn a few times a second, and what moves on top of it ──
    @property
    def lively(self):
        return self.prefs["animation"]

    @property
    def fps(self):
        return (
            2
            if not self.lively
            else 4 if self.d.active and self.d.live and self.d.live["phase"] == "discharge" else 8
        )

    def draw(self, c, t):
        if c.w < 84 or c.h < 24:
            c.clear()
            c.center(c.h // 2 - 1, "Окно слишком маленькое", TEXT, bold=True)
            c.center(c.h // 2, "Требуется не менее 84×24 символов", DIM)
            self.key_ = None
            return
        if t - self.t0 < 1.35 and self.lively:
            self.splash(c, t, t - self.t0)
            self.key_ = None
            self.tab_at = t
            return
        fresh = min(1, (t - self.tab_at) / 0.28) if self.lively else 1
        slow = 2 if self.lively and self.fps > 4 else 1
        key = (
            self.tab,
            c.w,
            c.h,
            int(t * slow),
            self.d.version,
            self.hover,
            self.row,
            self.scroll,
            self.metric,
            self.view,
            self.span,
            self.sel,
            self.d.busy,
            self.d.error,
            self.d.blind,
            len(self.pending),
            fresh,
        )
        if key != self.key_ or fresh < 1:
            c.clear()
            self.area = self.art = None
            self.header(c, t)
            (self.home, self.charts, self.table, self.options, self.journal)[self.tab](c, t)
            self.footer(c, t)
            if fresh < 1:
                c.dim(ease(fresh), 3, c.h - 3)
            if self.lively:
                sky(c, t, self.mode()[1], 3, c.h - 2, waves=2 * (self.tab > 1 or not self.d.live))
            self.key_ = key
            self.base = c.snap()
        else:
            c.restore(self.base)
        if self.art:
            self.tank(c, t, ease(fresh))
        self.tip(c)
        self.toast(c, t)
        self.last = t

    def cached(self, c, name, key, y0, y1, draw):
        """Draws rows y0..y1 only when `key` changes, otherwise copies them."""
        old = self.cache.get(name)
        if not old or old[0] != key:
            n, m = len(c.hits), len(c.quiet)
            area = self.area
            self.area = None
            draw()
            self.cache[name] = (
                key,
                [[r[i][:] for r in (c.ch, c.fg, c.bg, c.bd)] for i in range(y0, y1)],
                c.hits[n:],
                c.quiet[m:],
                self.area,
            )
            self.area = self.area or area
            return
        for i, r in enumerate(old[1], y0):
            c.ch[i], c.fg[i], c.bg[i], c.bd[i] = (v[:] for v in r)
        c.hits += old[2]
        c.quiet += old[3]
        self.area = old[4] or self.area

    def splash(self, c, t, age):
        c.clear()
        y = (c.h - 14) // 2
        out = 1 - ease((age - 1.1) / 0.25)
        for n, word in enumerate(("BATTERY", "WORKOUT")):
            rows = ["".join(TITLE[g][i] for g in word) for i in range(6)]
            w = len(rows[0])
            x = (c.w - w) // 2
            edge = ease((age - 0.12 * n) / 0.75) * (w + 14)
            for i, r in enumerate(rows):
                for j, ch in enumerate(r):
                    if ch != " " and j < edge:
                        q = ARCH(j / w * 0.8 + n * 0.12 - age * 0.25)
                        q = lerp(WHITE, q if ch == "█" else lerp(BG, q, 0.45), (edge - j) / 14)
                        c.put(x + j, y + n * 6 + i, ch, lerp(BG, q, out))
        text = "by Cactus"
        c.sweep((c.w - len(text)) // 2, y + 13, text, ARCH, 0, 40, False, ease((age - 0.35) / 0.5) * out)
        sky(c, t, ARCH, 0, c.h, out)

    def header(self, c, t):
        L = self.d.live
        f = self.reserve()[1] if L else None
        n = 5 if f is None else round(f * 5)
        col = self.mode()[1].main
        for i in range(5):
            c.put(3 + i, 1, "▰" if i < n else "▱", lerp(col, WHITE, 0.25 * i / 5) if i < n else MUTED)
        c.sweep(9, 1, "BATTERY WORKOUT", ARCH, int(t * 3) / 3 * 0.05, 50)
        x = c.w - 3 - sum(len(n) + 4 for n in TABS) + 4
        spot = []
        for i in range(c.w - 6):
            c.put(3 + i, 2, "─", lerp(BG, ARCH(i / c.w - int(t * 3) / 3 * 0.02), 0.30))
        for i, n in enumerate(TABS):
            c.put(
                x,
                1,
                n,
                WHITE if i == self.tab else TEXT if self.hover == f"tab{i}" else DIM,
                bold=i == self.tab,
            )
            c.hit(x - 2, 0, len(n) + 4, f"tab{i}", 3)
            spot.append((x, len(n)))
            x += len(n) + 4
        k = ease((t - self.tab_at) / 0.28) if self.lively else 1
        (ax, aw), (bx, bw) = spot[self.before], spot[self.tab]
        ax = round(ax + (bx - ax) * k)
        aw = round(aw + (bw - aw) * k)
        for i in range(ax - 1, ax + aw + 1):
            c.put(i, 2, "━", ARCH(i / c.w - int(t * 3) / 3 * 0.02), bold=True)

    def footer(self, c, t):
        y = c.h - 2
        on = self.d.active
        L = self.d.live
        hov = self.hover == "space"
        text = self.d.busy or ("Остановить" if on else "Запустить")
        col = WARN if self.d.busy else BAD if on else GOOD
        x = c.badge(
            3, y, f"{'■' if on else '▶'} {text}", WHITE if hov else col, lerp(BG, col, 0.50 if hov else 0.24)
        )
        c.hit(3, y - 1, x - 3, "space", 3)
        c.put(x + 1, y, "Пробел", TEXT)
        x += 10
        wrong = self.d.error or L and self.d.blind
        if wrong:
            note, dot = cut(wrong, c.w - x - 5), BAD
        elif self.tab and on and L:
            n, r = self.mode()
            note = f"{n} {clock(time.time() - L['since'])}" + (f" · цикл {L['cycle']}" if L["cycle"] else "")
            dot = r.main
        else:
            note = "Циклы выполняются, окно можно закрыть" if on else "Циклы остановлены"
            dot = GOOD if on else MUTED
        end = c.w - 5 - len(note)
        keys = [("Tab", "раздел"), ("↑↓", ("график", "график", "выбор", "выбор", "прокрутка")[self.tab])]
        keys += [("←→", "изменение")] * (self.tab == 3) + [("Q", "закрыть")]
        room = end - 3 - x
        wide = lambda: sum(len(k) + len(v) + 4 for k, v in keys) - 3
        while keys and (wrong or wide() > room):
            keys.pop(0 if len(keys) < 3 else -1)
        px = max(x, min((c.w - wide()) // 2, end - 3 - wide()))
        for k, v in keys:
            c.put(px, y, k, TEXT)
            c.put(px + len(k) + 1, y, v, DIM)
            px += len(k) + len(v) + 4
        if x < end or wrong:
            c.right(c.w - 3, y, note, BAD if wrong else DIM)
            pulse = 0.30 + 0.30 * math.sin(t * 2.4) if on and self.lively else 0
            c.put(end, y, "●" if on or wrong else "○", lerp(dot, BG, pulse))

    def mode(self):
        """Name and colours of what is going on."""
        L = self.d.live
        if not L:
            return "Загрузка данных", IDLE
        if L["phase"] != "idle":
            return PHASE.get(L["phase"], ("…", IDLE))
        return (
            ("Работа от батареи", ALONE)
            if not L["ac"]
            else ("Зарядка", CHARGE) if L["cur"] > 0 else ("Обычный режим", IDLE)
        )

    def toast(self, c, t):
        if not self.d.toast:
            return
        text, col, at, sec = self.d.toast
        age = t - at
        if age > sec:
            self.d.toast = None
            return
        k = min(1, ease(age / 0.25), ease((sec - age) / 0.3)) if self.lively else 1
        w = min(c.w - 8, len(text) + 6)
        x = (c.w - w) // 2
        y = c.h - 6
        c.frame(x, y, w, 3, lerp(BG, col, 0.7 * k), lerp(BG, PANEL, k))
        c.put(x + 3, y + 1, cut(text, w - 6), lerp(BG, WHITE, k))

    # ── screen 1: the battery now ──
    def home(self, c, t):
        L = self.d.live
        if not L:
            wrong = self.d.error or self.d.blind
            text = wrap(wrong or "Чтение данных батареи…", 66)
            y = c.h // 2 - len(text) // 2
            if wrong:
                c.frame((c.w - 74) // 2, y - 2, 74, len(text) + 4, WARN, PANEL, "Нет данных о батарее")
            for i, l in enumerate(text, y):
                c.center(i, l, TEXT if wrong else DIM)
            return
        low = c.h - 3
        chart = 0 if c.h < 29 else 7 if c.h < 31 else 8 if c.h < 33 else 9 if c.h < 36 else max(11, low - 25)
        body = low - 4 - (chart + 1 if chart else 0)
        tw = 13 if c.w >= 124 else 11 if c.w >= 108 else 9
        h = body
        self.art = (3, 4, h, tw)
        c.quiet.append((3, 3, (tw + 1) * 3 + 3, h + 1))
        X = 3 + (tw + 1) * 3 + 3 + 4
        R = c.w - 3 - X
        on = self.d.active
        title, ramp = self.mode()
        ph = L["phase"]
        self.legend(c, 4, 3 + h, X - 6, ph)
        if chart:
            c.hit(3, 4, X - 7, "view1", h - 1)
        blocks = dict(head=1, time=4, track=3, cards=5, last=1)
        need = 14
        for drop, n in (("last", 1), ("cards", 1)):
            if need > body:
                blocks[drop] -= n
                need -= n
        gaps = [
            b
            for b, _ in zip([b for b in ("time", "track", "cards", "last") if blocks[b]], range(body - need))
        ]
        y = 4
        for name, h in blocks.items():
            if name == "last":
                y = max(y, 2 + body)
            if h:
                y += name in gaps
                getattr(self, "home_" + name)(c, t, X, y, R, h, L, ph, on, title, ramp)
                y += h
        if chart:
            self.cached(
                c,
                "strip",
                (
                    int(t / (2 if self.span < 2 else 10)),
                    c.w,
                    c.h,
                    self.view,
                    self.span,
                    self.hover if self.hover and self.hover[:2] in ("vi", "sp") else 0,
                    len(self.d.points) > 2,
                ),
                low - chart,
                low,
                lambda: self.strip(c, 3, low - chart, c.w - 6, chart),
            )

    def home_head(self, c, t, x, y, w, h, L, ph, on, title, ramp):
        q = c.badge(x, y, title, ramp.main) + 1
        n = L.get("cycle") or 0
        if on and ph not in ("unplugged", "cooling"):
            c.put(q, y, f"цикл {n}" if n else "подготовка", TEXT)
        if on and L.get("since") and w > 60:
            c.right(x + w, y, "начало в " + time.strftime("%H:%M", time.localtime(L["since"])), MUTED)

    def home_time(self, c, t, x, y, w, h, L, ph, on, title, ramp):
        if not on:
            self.home_idle(c, x, y, w, L)
            return
        since = time.time() - L["since"]
        w += x
        x = big(c, x, y, clock(since), ramp, int(t * 3) / 3 * 0.05) + 2
        w -= x
        part = L.get("part") or {}
        plan = L.get("planned")
        usual = self.d.usual.get("top_up" if ph == "charge" and not L["cycle"] else ph)
        if plan:
            a, b = f"осталось {clock(plan - since)}", f"из {about(plan)}"
        elif ph == "unplugged":
            a, b = "ожидание питания от сети", ""
        elif ph == "cooling":
            a, b = "ожидание охлаждения", ""
        elif usual:
            left = usual - since
            a = f"{'осталось' if w > 17 else 'ещё'} ≈ {about(left)}" if left > 60 else "завершается"
            a, b = a if since < usual * 1.4 else "дольше обычного", f"обычно {about(usual)}"
        else:
            a, b = "оценка времени недоступна", "будет доступна после первого цикла"
        text = wrap(self.words(L), w)
        if len(text) > 2:
            text = []
        y += not text
        c.put(x, y, cut(a, w), WHITE, bold=True)
        if part.get("mah") is not None and ph in ("discharge", "charge", "balance", "unplugged"):
            b = f"{'отдано' if ph in ('discharge', 'unplugged') else 'принято'} {num(part['mah'])} мА·ч" + (
                " · " + b if b and len(b) + 23 < w else ""
            )
        c.put(x, y + 1, cut(b, w), TEXT)
        for i, l in enumerate(text):
            c.put(x, y + 1 + bool(b) + i, l, DIM)

    def home_idle(self, c, x, y, w, L):
        """No cycles: the big number is what all this is about, the minutes without the charger."""
        left, full = self.reserve()
        R = x + w
        text = "Пробел: запуск циклов. Перед первым разрядом батарея зарядится полностью."
        if left is not None:
            n = max(1, round(left))
            x = big(c, x, y, str(n), self.mode()[1], 0) + 2
            c.put(x, y, f"{plural(n, 'минута', 'минуты', 'минут')} автономной работы", WHITE, bold=True)
            note = "оценка при текущем заряде" if L["ac"] else "оценка оставшегося времени"
            c.put(x, y + 1, cut(note, R - x), TEXT)
            for i, l in enumerate(fit(text, R - x, 2)):
                c.put(x, y + 2 + i, l, DIM)
        else:
            c.put(x, y, "Циклы остановлены", WHITE, bold=True)
            for i, l in enumerate(fit(text, w, 3)):
                c.put(x, y + 1 + i, l, DIM)

    def words(self, L):
        strong = L["cells"].index(max(L["cells"])) + 1
        low = num((self.d.settings.get("discharge_to_mv") or 3300) / 1000, 2)
        return {
            "charge": (
                f"Заряд идёт импульсами: ячейка {strong} заполняется раньше других."
                if L.get("cycle")
                else "Дозаряд: первый разряд начинается с полной батареи."
            ),
            "rest_first": "Напряжение ячеек стабилизируется. Далее: первый разряд.",
            "discharge": f"Ноутбук работает от батареи, пока на слабой ячейке больше {low} В.",
            "rest_empty": "Напряжение ячеек стабилизируется. Далее: заряд.",
            "balance": "Дополнительное время на заряде: уровни ячеек сближаются.",
            "rest_full": "Напряжение ячеек стабилизируется. Далее: следующий разряд.",
            "unplugged": "После подключения питания циклы продолжатся автоматически.",
            "cooling": "Температура выше допустимой. Заряд отключён до охлаждения.",
        }.get(L["phase"], "")

    def plan(self, L):
        """The whole cycle as (name, colours, seconds, passed 0..1); finished phases with their real length."""
        ph = L["phase"]
        now = time.time() - L["since"]
        g = lambda k, d: (self.d.settings.get(k) or d) * 60
        u = self.d.usual
        if not L.get("cycle"):
            order = [
                ("charge", u.get("top_up") or 900),
                ("rest_first", 300),
                ("discharge", u.get("discharge") or 600),
            ]
        else:
            order = (
                [
                    ("discharge", u.get("discharge") or 600),
                    ("rest_empty", g("rest_empty_min", 20)),
                    ("charge", u.get("charge") or 2400),
                ]
                + [("balance", g("balance_min", 0))]
                * (bool(self.d.settings.get("balance_min")) or ph == "balance")
                + [("rest_full", g("rest_full_min", 20))]
            )
        at = next((i for i, (k, _) in enumerate(order) if k == ph), None)
        if at is None:
            return []
        real = {}
        if L.get("cycle"):
            for r in reversed(self.d.rows):
                if r["phase"] in ("start", "plugged") or r["cycle"] != L["cycle"]:
                    break
                if r["phase"] in PHASE and not r.get("interrupted"):
                    real.setdefault(r["phase"], r["seconds"])
        out = []
        for i, (k, sec) in enumerate(order):
            sec = L.get("planned") or max(sec, now * 1.04) if i == at else real.get(k, sec) if i < at else sec
            out.append((k, PHASE[k][1], max(1, sec), 1 if i < at else min(1, now / sec) if i == at else 0))
        return out

    def home_track(self, c, t, x, y, w, h, L, ph, on, title, ramp):
        """The phases of the cycle as stations on a line, each as long as it takes; behind the light one lies what is done."""
        plan = self.plan(L) if on else []
        if not plan:
            stop = next((r for r in reversed(self.d.rows) if r["phase"] == "stop"), None)
            if ph == "unplugged":
                c.put(x, y, cut("Показания батареи записываются в журнал.", w), DIM)
            elif not on and stop:
                calm = stop["why"] in CALM
                c.put(x, y, "■", MUTED if calm else WARN)
                text = f"Последняя остановка: {day(stop['at'])}, {stop['at'][11:16]}, {stop['why']}"
                c.put(x + 2, y, cut(text, w - 2), DIM if calm else WARN)
            return
        n = len(plan)
        free = w - (n - 1)
        least = min(13, free // n - 1)
        total = sum(p[2] for p in plan)
        ws = [max(least, int(free * p[2] / total)) for p in plan]
        while sum(ws) > free:
            ws[ws.index(max(ws))] -= 1
        ws[ws.index(max(ws))] += free - sum(ws)
        for (k, r, sec, done), pw in zip(plan, ws):
            now = k == ph
            pulse = 0.25 + 0.25 * math.sin(t * 3) if now and self.lively else 0
            c.put(
                x,
                y,
                "◉" if now else "●" if done else "○",
                lerp(r.main, WHITE, pulse) if done or now else MUTED,
            )
            f = done * (pw - 2)
            for i in range(pw - 2):
                part = min(1, max(0, f - i))
                c.put(
                    x + 2 + i,
                    y,
                    "━" if part > 0.75 else "╸" if part > 0.25 else "─",
                    lerp(BG, r(i / 90), 1 if part > 0.25 else 0.35),
                )
            name = PHASE[k][0] if k != "charge" or L.get("cycle") else "Дозаряд"
            c.put(x, y + 1, cut(name, pw), WHITE if now else DIM, bold=now)
            rough = now and not L.get("planned")
            c.put(x, y + 2, cut("≈ " * (rough and sec >= 60) + about(sec), pw), DIM if now or done else MUTED)
            x += pw + 1

    def reserve(self):
        return model.reserve(self.d.rows, self.d.cycles, self.d.live, self.d.gauge)

    def home_cards(self, c, t, x, y, w, h, L, ph, on, title, ramp):
        n = 4 if w >= 56 else 3
        cw = (w - (n - 1) * 2) // n
        cur = L["cur"]
        temp = L["temp"]
        left, full = self.reserve()
        recent = [p for p in self.d.points[-300:] if p[0] > time.time() - 1200]
        short = cw < 15
        cards = [
            (
                "Напряж." if short else "Напряжение",
                num(L["volt"] / 1000, 2) + " В",
                TEXT,
                "view0",
                [p[7] for p in recent],
            ),
            (
                "Ток",
                num(cur, sign=bool(cur)) + " мА",
                ramp.main if cur else TEXT,
                "view2",
                [p[2] for p in recent],
            ),
            (
                "Темп." if short else "Температура",
                f"{temp} °C",
                BAD if temp > 38 else WARN if temp > 33 else TEXT,
                "view3",
                [p[6] for p in recent],
            ),
            (
                "Запас" if short else "Автономность",
                "—" if left is None else f"≈ {left:.0f} мин",
                BAD if full is not None and full < 0.15 else TEXT,
                None,
                full,
            ),
        ][-n if n < 4 else 0 :]
        for i, (name, value, col, key, vals) in enumerate(cards):
            q = x + i * (cw + 2)
            picked = key == f"view{self.view}"
            c.card(q, y, cw, h, ramp.main if picked else None, key and self.hover == key)
            c.put(q + 2, y + 1, cut(name, cw - 3), TEXT if picked else DIM)
            c.put(q + 2, y + 2, cut(value, cw - 3), WHITE if col is TEXT else col, bold=True)
            if key:
                c.hit(q, y, cw, key, h)
            if h < 5:
                continue
            if key:
                spark(
                    c,
                    q + 2,
                    y + 3,
                    cw - 4,
                    [v for _, v in bins(list(enumerate(vals)), 0, max(1, len(vals)), (cw - 4) * 2)],
                    lerp(BG, ramp.main, 0.75),
                )
            elif vals is not None:
                for j in range(cw - 4):
                    part = min(1, max(0, vals * (cw - 4) - j))
                    c.put(q + 2 + j, y + 3, "━", lerp(FAINT, lerp(BAD, GOOD, vals * 1.4), part))

    def home_last(self, c, t, x, y, w, h, L, ph, on, title, ramp):
        cs = self.d.cycles
        key, text, _ = self.d.verdict
        ic, col = SIGN[key]
        if not cs:
            c.put(x, y, "Завершённых циклов нет", DIM)
            return
        cs = [v for v in cs if v["whole"]] or cs
        q = cs[-1]
        best = max(v["mah"] for v in cs)
        bits = [
            ("Последний разряд ", DIM),
            (f"{num(q['mah'])} мА·ч", TEXT),
            ("   Лучший ", DIM),
            (f"{num(best)} мА·ч", GOOD),
            (f"   {ic} ", col),
            (text, col),
        ]
        if sum(len(b) for b, _ in bits) > w:
            bits = bits[:4] if len(text) + 2 > w else [(f"{ic} ", col), (text, col)]
        for b, k in bits:
            c.put(x, y, b, k)
            x += len(b)
        if bits[-1][0] == text:
            c.hit(x - len(text) - 2, y, len(text) + 2, "tab1")

    def legend(self, c, x, y, w, ph):
        """What bright and dim mean, with the number that matters: what the battery will still give."""
        left = self.d.gauge.left()
        if left is None:
            c.put(x, y, cut("Уровень по напряжению ячеек", w), MUTED)
            return
        more = (
            f"+{num(-left)} мА·ч сверх обычного"
            if left <= -1 and ph in ("discharge", "unplugged", "rest_empty")
            else ""
        )
        bits = (
            [(f"доступно {num(left)} мА·ч", DIM, 1), ("остаётся в ячейках", MUTED, 0.42)]
            if left >= 1
            else [("остаётся в ячейках", DIM, 0.42)]
        )
        for text, col, k in bits:
            if x + 4 + len(text) > w + 4:
                break
            for i in range(3):
                c.put(x + i, y, "▆", lerp(BG, CELL[i], k))
            c.put(x + 4, y, text, col)
            x += len(text) + 6
        if more and x + len(more) <= w + 4:
            c.put(x, y, more, GOOD)

    def tank(self, c, t, k):
        """The real charge of every cell. It is counted: the voltage sags under load and would only pretend that the cell
        is empty."""
        L = self.d.live
        g = self.d.gauge
        x, y, h, tw = self.art
        dt = min(0.5, t - self.last)
        goal = g.v or [model.full(mv) for mv in L["cells"]]
        self.levels = (
            goal
            if not self.levels or not self.lively
            else [a + (b - a) * min(1, dt * 2.5) for a, b in zip(self.levels, goal)]
        )
        way = (
            -1
            if L["phase"] in ("discharge", "unplugged")
            else (
                1
                if L["phase"] in ("charge", "balance") and self.d.active
                else (L["cur"] > 0) - (L["cur"] < 0)
            )
        )  # it charges in bursts; the picture stays calm
        battery(
            c,
            x,
            y,
            h - 1,
            tw,
            [(v * k, lo * k, col) for v, lo, col in zip(self.levels, g.low or (0, 0, 0), CELL)],
            2,
            self.mode()[1].main,
            int(t * (8 if way > 0 else 6)),
            way if self.lively else 0,
        )
        for i, mv in enumerate(L["cells"]):
            q = x + 2 + i * (tw + 1)
            name = f"● ячейка {i + 1}" if tw > 9 else f"● {i + 1}"
            c.center(y + h - 4, num(mv / 1000, 3) + " В", lerp(BG, WHITE, k), q, tw, bold=True)
            q += (tw - len(name)) // 2
            c.put(q, y + h - 3, name, lerp(BG, DIM, k))
            c.put(q, y + h - 3, "●", lerp(BG, CELL[i], k))

    # ── the chart of the last hours ──
    def strip(self, c, x, y, w, h):
        px = x
        for i, (n, *_) in enumerate(VIEWS):
            key = f"view{i}"
            c.put(
                px,
                y,
                n,
                WHITE if i == self.view else TEXT if self.hover == key else MUTED,
                bold=i == self.view,
            )
            c.hit(px - 1, y, len(n) + 2, key)
            px += len(n) + 3
        line = px - 2
        px = x + w
        for i, (_, n) in reversed(list(enumerate(SPANS))):
            key = f"span{i}"
            c.right(
                px,
                y,
                n,
                WHITE if i == self.span else TEXT if self.hover == key else MUTED,
                bold=i == self.span,
            )
            c.hit(px - len(n) - 1, y, len(n) + 2, key)
            px -= len(n) + 3
        c.put(line, y, "─" * (px + 2 - line), FAINT)
        now = time.time()
        all_ = self.d.points
        first = bisect.bisect_left(all_, (now - SPANS[self.span][0],))
        pts = all_[first:]
        name, cols, unit, dec, least = VIEWS[self.view]
        X, W, Y, H = x + 6, w - 13, y + 1, h - 2
        c.quiet.append((0, Y, c.w, H + 1))
        if len(pts) < 3:
            c.center(y + h // 2, "График появится через минуту", MUTED)
            return
        x0 = max(now - SPANS[self.span][0], pts[0][0])
        x1 = now
        ts = [p[0] for p in pts]
        vals = [p[k] / unit for p in pts for k in cols]
        lo, hi = min(vals), max(vals)
        pad = max((hi - lo) * 0.08, least)
        lo -= pad
        hi += pad
        names = {
            "discharge": "разряд",
            "charge": "заряд",
            "balance": "балансировка",
            "unplugged": "питание отключено",
        }
        run = [None, 0]
        marks = []
        for i in range(W + 1):
            p = pts[min(len(pts) - 1, bisect.bisect_left(ts, x0 + (x1 - x0) * i / W))] if i < W else None
            ph = (
                p and p[1]
                if p and abs(p[0] - (x0 + (x1 - x0) * i / W)) < max(120, (x1 - x0) / W * 2)
                else None
            )
            if ph != run[0]:
                marks.append((*run, i))
                run = [ph, i]
            if ph in names:
                for r in range(H):
                    c.bg[Y + r][X + i] = lerp(BG, PHASE[ph][1].main, 0.10 - 0.05 * r / H)
        for r in (0, H // 2, H - 1):
            c.right(X - 1, Y + r, num(hi - (hi - lo) * (r + 0.5) / H, dec), MUTED)
            c.put(X, Y + r, "┈" * W, lerp(BG, FAINT, 0.6))
        for ph, a, b in marks:
            if ph in names and b - a > len(names[ph]) + 1:
                c.put(
                    X + a + 1,
                    Y + (H - 1) * (ph in ("charge", "balance")),
                    names[ph],
                    lerp(BG, PHASE[ph][1].main, 0.60),
                )
        series = []
        for i, k in enumerate(cols):
            line = []
            last = None
            for p in pts:
                if last and p[0] - last > 300:
                    line.append((p[0], None))
                line.append((p[0], p[k] / unit))
                last = p[0]
            series.append((
                bins(line, x0, x1, W * 2),
                CELL[i] if len(cols) > 1 else (DRAIN if self.view == 2 else ALONE).main,
            ))
        if len(cols) < 2:
            under(
                c,
                X,
                Y,
                W,
                H,
                [q for q in series[0][0] if q[1] is not None],
                series[0][1],
                lo,
                hi,
                x0,
                x1,
                0.25,
            )
        plot(c, X, Y, W, H, series, lo, hi, x0, x1)
        r = -1
        order = sorted(range(len(cols)), key=lambda i: -pts[-1][cols[i]])
        for n, i in enumerate(order):
            v = pts[-1][cols[i]] / unit
            r = min(H - len(order) + n, max(r + 1, int((hi - v) / (hi - lo) * H)))
            # one below the other, never in the same row
            c.put(X + W + 1, Y + r, num(v, dec), series[i][1], bold=True)
        step = next(
            v for v in (60, 300, 600, 1800, 3600, 7200, 10800, 21600) if (x1 - x0) / v <= max(2, W // 14)
        )
        off = time.localtime().tm_gmtoff
        q = (int((x0 + off) // step) + 1) * step - off
        while q < x1:
            px = X + int((q - x0) / (x1 - x0) * W)
            text = time.strftime("%H:%M", time.localtime(q))
            if X + 2 <= px and px + 3 < X + W - 7:
                c.put(px - 2, Y + H, text, MUTED)
            q += step
        c.right(X + W, Y + H, "сейчас", MUTED)
        self.area = ("strip", X, Y, W, H, x0, x1, pts, ts)

    def plate(self, c, mx, my, head, body, col=WHITE):
        """A small window at the mouse. body: (text, colour), or (name, value, colour) with the value on the right."""
        w = max(len(head) + 6, *(sum(len(v) for v in b[:-1]) + 3 * len(b) - 2 for b in body))
        h = len(body) + 2
        x = mx + 2 if mx + 2 + w < c.w - 2 else mx - w - 1
        y = max(3, min(my - 1, c.h - 3 - h))
        c.frame(x, y, w, h, lerp(BG, col, 0.7), PANEL, head, col)
        for r, b in enumerate(body, y + 1):
            c.put(x + 2, r, b[0], b[-1] if len(b) < 3 else DIM)
            if len(b) > 2:
                c.right(x + w - 2, r, b[1], b[2])

    def about_cell(self, c, i):
        L = self.d.live
        g = self.d.gauge
        mv = L["cells"]
        v = (self.levels or [0] * 3)[i]
        rest = next(
            (
                r["cells"]
                for r in reversed(self.d.rows)
                if r["phase"][:4] == "rest" and r.get("seconds", 0) >= 240 and r.get("cells")
            ),
            None,
        )
        body = [
            ("Уровень заряда, ±5 %", f"{num(v * 100, 1)} %", WHITE),
            ("Напряжение", f"{num(mv[i] / 1000, 3)} В", TEXT),
        ]
        if rest:
            body.append(("Напряжение покоя", f"{num(rest[i] / 1000, 3)} В", TEXT))
        if g.ohm:
            body.append(("Сопротивление", f"{num(g.ohm[i] * 1000)} мОм", TEXT))
        if g.low:
            body.append(("Рабочий диапазон", f"{num(g.low[i] * 100)}–{num(g.top[i] * 100)} %", TEXT))
        if g.weak is not None:
            body.append(
                ("Слабая ячейка: ограничивает разряд", WARN)
                if i == g.weak
                else (
                    ("Сильная ячейка: ограничивает заряд", DIM)
                    if mv[i] == max(mv)
                    else (
                        "Наименьший уровень заряда" if v == min(self.levels) else "Средний уровень заряда",
                        DIM,
                    )
                )
            )
        self.plate(c, *self.mouse, f"Ячейка {i + 1}", body, CELL[i])

    def tip(self, c):
        """The values under the mouse: a cell of the battery, or a moment on a chart."""
        if self.art and self.d.live:
            x, y, h, tw = self.art
            i, off = divmod(self.mouse[0] - x - 2, tw + 1)
            if 0 <= i < 3 and off < tw and y < self.mouse[1] < y + h - 2:
                self.about_cell(c, i)
                return
        if not self.area:
            return
        kind, X, Y, W, H, x0, x1, pts, xs = self.area
        mx, my = self.mouse
        if not (X <= mx < X + W and Y <= my < Y + H) or not pts:
            return
        at = x0 + (x1 - x0) * (mx - X + 0.5) / W
        i = min(len(xs) - 1, bisect.bisect_left(xs, at))
        i -= i > 0 and at - xs[i - 1] < xs[i] - at
        if kind == "strip":
            p = pts[i]
            if abs(p[0] - at) > max(180, (x1 - x0) / W * 3):
                return
            head = time.strftime("%H:%M:%S", time.localtime(p[0]))
            body = [(PHASE.get(p[1], ("",))[0], DIM)]
            if self.view < 2:
                body += [
                    (
                        f"Ячейка {n + 1}",
                        f"{num(p[8 + n] * 100, 1)} %" if self.view else f"{num(p[3 + n] / 1000, 3)} В",
                        CELL[n],
                    )
                    for n in range(3)
                ]
            body += [
                ("Ток", f"{num(p[2], sign=bool(p[2]))} мА", TEXT),
                ("Температура", f"{p[6]} °C", TEXT),
            ]
        elif kind == "cycles":
            q = pts[i]
            mx = X + round((q["n"] - x0) / (x1 - x0) * (W * 2 - 1)) // 2
            k, n, u, get, d, _ = METRICS[self.metric]
            group = self.d.signs["spread" if k == "spread" else "mah"]["cycles"]
            head = f"Цикл {q['n']}"
            name = METRICS[self.metric][1]
            body = [
                (f"{day(q['at'])}, {q['at'][11:16]}", DIM),
                (name, f"{num(get(q), d) if get(q) is not None else '—'} {u}", WHITE),
                *[
                    (n, v, TEXT)
                    for n, v in (("Ток", f"{num(q['load'])} мА"), ("Температура", f"{q['temp']} °C"))
                    if n != name
                ],
                ("Сопоставимый цикл" if q["n"] in group else "Несопоставимый цикл", DIM),
            ]
        else:
            return
        for r in range(H):
            if c.ch[Y + r][mx] in " ┈▀":
                c.put(mx, Y + r, "│", MUTED)
        self.plate(c, mx, my, head, body)

    # ── screen 2: is it getting better? ──
    def charts(self, c, t):
        grow = ease((t - self.chart_at) / 0.6) if self.lively and self.metric != 6 else 1
        self.cached(
            c,
            "charts",
            (
                self.d.version,
                c.w,
                c.h,
                self.metric,
                self.hover if self.hover and self.hover[:2] == "me" else 0,
                grow,
            ),
            3,
            c.h - 3,
            lambda: self.draw_charts(c, grow),
        )

    chart_at = 0

    def draw_charts(self, c, grow):
        d = self.d
        key, text, why = d.verdict
        ic, col = SIGN[key]
        w = c.w - 6
        n = sum(q["n"] > 0 for q in d.cycles)  # number 0 was a measurement before the first cycle
        since = f"{n} {plural(n, 'цикл', 'цикла', 'циклов')} с {day(d.cycles[0]['at'])}" if n else ""
        c.heading(3, 4, w, "Состояние батареи", note=since)
        c.put(3, 5, ic, col, bold=True)
        c.put(5, 5, text, WHITE if key == "few" else col, bold=True)
        c.put(5, 6, cut(why, c.w - 8), DIM)
        y = 8
        if c.h >= 30:
            cw = (w - 4) // 3
            for i, (k, name, unit, mul, m) in enumerate((
                ("mah", "Ёмкость", "мА·ч", 1, 0),
                ("ohm", "Сопротивление", "мОм", 1000, 2),
                ("spread", "Разброс ячеек", "мВ", 1, 3),
            )):
                q = d.signs[k]
                tr = q["trend"]
                ic, col = SIGN[q["way"]]
                x = 3 + i * (cw + 2)
                picked = self.metric == m
                c.card(x, y, cw, 5, col if picked else None, self.hover == f"metric{m}")
                c.hit(x, y, cw, f"metric{m}", 5)
                c.put(x + 2, y + 1, name, TEXT if picked else DIM)
                word = {
                    "up": "улучшение",
                    "down": "ухудшение",
                    "flat": "без изменений",
                    "few": f"{q['n']} из {model.ENOUGH} циклов",
                }[q["way"]]
                c.right(x + cw - 2, y + 1, f"{ic} {word}" if len(name + word) < cw - 7 else ic, col)
                if tr:
                    v = f"{num(tr['first'] * mul)} → {num(tr['last'] * mul)} {unit}"
                    c.put(x + 2, y + 2, v, WHITE, bold=True)
                    c.right(x + cw - 2, y + 2, num(tr["change"], sign=True) + " %", DIM)
                else:
                    c.put(x + 2, y + 2, "нет данных", MUTED)
                spark(
                    c,
                    x + 2,
                    y + 3,
                    cw - 4,
                    [METRICS[m][3](v) for v in d.cycles if v["n"] in q["cycles"]][-cw * 2 :],
                    lerp(BG, col, 0.8),
                )
            y += 6
        x = 3
        for i, (_, n, *_) in enumerate(METRICS):
            if x + len(n) < c.w - 3:
                c.put(
                    x,
                    y,
                    n,
                    WHITE if i == self.metric else TEXT if self.hover == f"metric{i}" else MUTED,
                    bold=i == self.metric,
                )
                c.hit(x - 1, y, len(n) + 2, f"metric{i}")
                x += len(n) + 3
        k, n, unit, get, dec, note = METRICS[self.metric]
        end = c.w - 3
        if x + len(note) < end:
            c.right(end, y, note, MUTED)
            end -= len(note) + 1
        c.put(x - 2, y, "─" * (end - x + 2), FAINT)
        X, Y, W, H = 10, y + 2, c.w - 14, c.h - 5 - (y + 2)
        c.quiet.append((0, y + 1, c.w, H + 3))
        if k == "curves":
            self.curves(c, X, Y, W, H, d.cycles, None)
            return
        pts = [
            q for q in d.cycles if get(q) is not None and (q["whole"] or k not in ("mah", "minutes"))
        ]  # a discharge that was cut short is no result
        if not pts:
            c.center(Y + H // 2, "График появится после первого цикла", MUTED)
            return
        vals = [get(q) for q in pts]
        lo, hi = min(vals), max(vals)
        pad = max((hi - lo) * 0.12, abs(hi) * 0.02, 0.5)
        lo -= pad
        hi += pad
        a, b = pts[0]["n"], pts[-1]["n"]
        a, b = (a, b) if b > a else (a - 1, b + 1)
        group = d.signs["spread" if k == "spread" else "mah"]["cycles"]
        mark = [(q["n"], lo + (get(q) - lo) * grow) for q in pts]
        line = [v for v in mark if v[0] in group or k in ("load", "temp")]
        line = line if len(line) > 1 else mark  # the line joins only what can be compared
        for r in sorted({0, H // 3, 2 * H // 3, H - 1}):
            c.put(X, Y + r, "┈" * W, lerp(BG, FAINT, 0.7))
            c.right(X - 1, Y + r, num(hi - (hi - lo) * (r + 0.5) / H, dec), MUTED)
        under(c, X, Y, W, H, line, BLUE, lo, hi, a, b, 0.34)
        same = [q for q in pts if q["n"] in group]
        tr = (
            model.trend([q["n"] for q in same], [get(q) for q in same])
            if k in ("mah", "minutes", "ohm", "spread")
            else None
        )
        if tr and grow == 1:
            f = lambda v: tr["base"] + tr["slope"] * v
            e = (b - a) / 60
            dash = [(a + i * e, f(a + i * e) if i % 3 else None) for i in range(61)]
            plot(c, X, Y, W, H, [(dash, VIOLET)], lo, hi, a, b)
        plot(c, X, Y, W, H, [(line, CYAN)], lo, hi, a, b)
        step = max(1, math.ceil(len(pts) / (W / 3)))
        for i, (q, (n_, v)) in enumerate(zip(pts, mark)):
            if i % step and q is not pts[-1]:
                continue
            px = X + round((n_ - a) / (b - a) * (W * 2 - 1)) // 2
            py = min(H - 1, max(0, round((hi - v) / (hi - lo) * (H * 4 - 1)) // 4))
            c.put(
                px,
                Y + py,
                "●" if q["n"] in group else "○",
                WHITE if q is pts[-1] else CYAN if q["n"] in group else DIM,
                bold=True,
            )
        ticks = max(1, math.ceil((b - a) / max(1, W // 12)))
        for i in range(math.ceil(a), int(b) + 1):
            if (i - math.ceil(a)) % ticks == 0:
                px = X + round((i - a) / (b - a) * (W * 2 - 1)) // 2
                c.put(min(px, X + W - len(str(i))), Y + H, str(i), MUTED)
        legend = "● сопоставимые циклы   ○ другой ток или температура"
        c.put(X, Y + H + 1, legend, MUTED)
        if tr:
            c.put(X + len(legend) + 3, Y + H + 1, "╍", VIOLET)
            luck = num(tr["p"] * 100) if tr["p"] >= 0.01 else "< 1"
            texts = (f"тренд, вероятность случайности {luck} %", f"тренд, случайность {luck} %", "тренд")
            text = next((v for v in texts if X + len(legend) + 5 + len(v) < c.w - 2), "")
            c.put(X + len(legend) + 5, Y + H + 1, text, MUTED)
        self.area = ("cycles", X, Y, W, H, a, b, pts, [q["n"] for q in pts])

    def curves(self, c, X, Y, W, H, cs, pick):
        """The weakest cell during the discharges. pick: one cycle to compare, or None for all of them."""
        have = [(q, self.d.curves[q["at"]]) for q in cs if q["at"] in self.d.curves]
        if not have:
            c.center(Y + H // 2, "Данных о разрядах нет", MUTED, X, W)
            return
        best = max(have, key=lambda v: v[0]["mah"] * v[0]["whole"])[0]
        have = have[-40:] if pick is None else [v for v in have if v[0] in (best, pick)]
        low = lambda q: [(p[0] / 60, min(p[1:4]) / 1000) for p in q if p[4] > 0 or not p[0]]
        lines_ = [(q, low(v)) for q, v in have]
        allv = [p for _, l in lines_ for p in l]
        if len(allv) < 2:
            return
        x1 = max(p[0] for p in allv)
        lo = min(p[1] for p in allv) - 0.03
        hi = max(p[1] for p in allv) + 0.03
        series = []
        for i, (q, l) in enumerate(lines_):
            series.append((
                l,
                (
                    GOOD
                    if q is best
                    else (WHITE if q is (pick or lines_[-1][0]) else lerp(FAINT, BLUE, (i + 1) / len(lines_)))
                ),
            ))
        series.sort(key=lambda v: (v[1] is WHITE, v[1] is GOOD))
        for r in sorted({0, H // 2, H - 1}):
            c.put(X, Y + r, "┈" * W, lerp(BG, FAINT, 0.7))
            c.right(X - 1, Y + r, num(hi - (hi - lo) * (r + 0.5) / H, 2), MUTED)
        plot(c, X, Y, W, H, series, lo, hi, 0, x1)
        step = next(v for v in (1, 2, 5, 10, 20, 60, 1e9) if x1 / v <= max(2, W // 10))
        q = 0
        while q < x1 - step * 0.3 and step < 1e9:
            c.put(X + int(q / x1 * W), Y + H, f"{q:.0f}", MUTED)
            q += step
        c.right(X + W, Y + H, "мин", MUTED)
        x = X
        for text, col in (
            ((f"━ цикл {pick['n']}, лучший", GOOD),)
            if pick is best
            else ((f"━ {'цикл ' + str(pick['n']) if pick else 'последний'}", WHITE), ("━ лучший", GOOD))
            + ((("━ остальные: чем ярче, тем новее", BLUE),) if not pick else ())
        ):
            if x + len(text) < X + W:
                c.put(x, Y + H + 1, text[0], col)
                c.put(x + 2, Y + H + 1, text[2:], MUTED)
                x += len(text) + 3

    # ── screen 3: every cycle ──
    def table(self, c, t):
        self.cached(
            c,
            "table",
            (self.d.version, c.w, c.h, self.sel, self.hover if self.hover and self.hover[:2] == "cy" else 0),
            3,
            c.h - 3,
            lambda: self.draw_table(c),
        )

    def draw_table(self, c):
        cs = self.d.cycles[::-1]
        y = 5
        low = c.h - 4
        if not cs:
            c.center(c.h // 2 - 1, "Завершённых циклов нет", TEXT)
            c.center(c.h // 2, "Пробел: запуск циклов", MUTED)
            return
        self.sel = max(0, min(self.sel, len(cs) - 1))
        room = low - y - 1
        first = max(0, min(self.sel - room // 2, len(cs) - room))
        best = max(q["mah"] for q in [q for q in cs if q["whole"]] or cs)
        same = self.d.signs["mah"]["cycles"]
        side = c.w >= 118
        w = 65 if side else c.w - 6
        c.heading(3, 4, w, f"Циклы · {len(cs)}")
        columns = (("№", 9), ("мА·ч", 28), ("мин", 48), ("мА", 54), ("°C", 59), ("разброс", 67))
        for n, px in columns:
            c.right(px, y, n, MUTED)
        c.put(11, y, "завершён", MUTED)
        not side and w > 86 and c.put(71, y, "сопротивление", MUTED)
        for i, q in enumerate(cs[first : first + room]):
            yy = y + 1 + i
            on = first + i == self.sel
            hov = self.hover == f"cyc{first + i}"
            col = TEXT if q["n"] in same else DIM
            if on:
                c.pill(3, yy, w)
            elif hov:
                c.fill(3, yy, w, 1, PANEL)
            for v, (_, px) in zip(
                (
                    str(q["n"]),
                    num(q["mah"]),
                    num(q["minutes"], 1),
                    num(q["load"]),
                    str(q["temp"]),
                    num(q["spread"]),
                ),
                columns,
            ):
                c.right(px, yy, v, WHITE if on else col, bold=on)
            c.put(11, yy, f"{q['at'][8:10]}.{q['at'][5:7]} {q['at'][11:16]}", WHITE if on else DIM)
            f = q["mah"] / best * 12
            c.hit(3, yy, w, f"cyc{first + i}")
            for j in range(12):
                part = min(1, max(0, f - j))
                tone = GOOD if q["mah"] == best else REST(j / 40 + 0.1)
                back = lerp(BG, tone, 0.45) if on else FAINT
                c.put(30 + j, yy, "━", lerp(back, tone, part * (1 if q["n"] in same else 0.5)))
            if not side and w > 86 and q["ohm"]:
                c.put(71, yy, " / ".join(num(o * 1000) for o in q["ohm"]) + " мОм", col)
        if len(cs) > room:
            f = (self.sel + 0.5) / len(cs)
            c.put(3 + w, y + 1 + int(f * room), "▐", MUTED)
        if side:
            self.detail(c, 7 + w, 4, c.w - 10 - w, low - 4, cs[self.sel], best, same)

    def detail(self, c, x, y, w, h, q, best, same):
        c.heading(x, y, w, f"Цикл {q['n']}", note=f"{day(q['at'])}, {q['at'][11:16]}")
        ramp = CHARGE if q["mah"] == best else REST
        px = big(c, x, y + 2, num(q["mah"]), ramp) + 1
        tag, col = (
            ("Прерван", WARN)
            if not q["whole"]
            else (
                ("Лучший результат", GOOD)
                if q["mah"] == best
                else ("Сопоставимый цикл" if q["n"] in same else "Несопоставимый цикл", MUTED)
            )
        )
        for i, (text, k) in enumerate((
            ("мА·ч отдано", WHITE),
            (f"{lasted(q['minutes'] * 60)}, {num(q['wh'], 2)} Вт·ч", TEXT),
            (f"{num(q['load'])} мА, {num(q['watts'], 1)} Вт, {q['temp']} °C", DIM),
            (tag, col),
        )):
            c.put(px, y + 2 + i, cut(text, x + w - px), k, bold=not i)
        yy = y + 7
        heads = ["в начале", "в конце", "в покое", "мОм", "прирост"]
        gap = max(8, min(10, (w - 9) // 5))
        cols = [x + 12 + i * gap for i in range(5)]
        c.put(x, yy, "ячейка", MUTED)
        for px, n in zip(cols, heads):
            if px + 4 <= x + w:
                c.right(px + 4, yy, n, MUTED)
        for i in range(3):
            vals = [
                num(q["before"][i] / 1000, 3),
                num(q["end"][i] / 1000, 3),
                num(q["empty"][i] / 1000, 3) if q.get("empty") else "—",
                num(q["ohm"][i] * 1000) if q["ohm"] else "—",
                num(q["gain"][i], sign=True) + " мВ" if q.get("gain") else "—",
            ]
            c.put(x, yy + 1 + i, "●", CELL[i])
            c.put(x + 2, yy + 1 + i, str(i + 1), TEXT)
            for px, v in zip(cols, vals):
                if px + 4 <= x + w:
                    c.right(px + 4, yy + 1 + i, v, TEXT)
        yy += 5
        if q.get("charged"):
            text = (
                f"Заряд: {num(q['charged'])} мА·ч за {about(q['charge_min'] * 60)}, прерываний {q['pauses']}"
            )
            text += f", балансировка {about(q['levelled'] * 60)}" if q.get("levelled") else ""
            c.put(x, yy, cut(text, w), DIM)
        yy += 2
        H = y + h - yy - 3
        if H >= 6:
            c.heading(x, yy, w, "Напряжение слабой ячейки")
            c.quiet.append((x, yy + 1, c.w - x, H + 2))
            self.curves(c, x + 5, yy + 2, w - 5, H - 2, self.d.cycles, q)

    # ── screen 4: settings ──
    def value(self, k):
        return self.prefs[k] if k in self.prefs else self.pending.get(k, self.d.settings.get(k))

    def options(self, c, t):
        n = len(OPTIONS)
        heads = len(GROUPS)
        W = min(c.w - 6, 96)
        x = (c.w - W) // 2
        R = x + W - 2
        room = c.h - 7
        loose = (
            room >= n * 2 + heads * 2 - 1
        )  # every setting with its explanation below, otherwise only the chosen one
        gap = min(2, max(0, (room - n * (1 + loose) - heads - 3 * (not loose)) // (heads - 1)))
        y = 4
        i = 0
        for g, items in GROUPS:
            c.heading(
                x, y, W, g, note="применяются со следующего этапа" if g == "Циклы" and self.d.active else ""
            )
            y += 1
            for k, name, vals, show, hint in items:
                on = i == self.row
                hov = (
                    self.hover
                    and self.hover.rstrip("0123456789:") in ("row", "less", "more", "flip", "pick")
                    and int(re.search(r"\d+", self.hover).group()) == i
                )
                v = self.value(k)
                if on:
                    c.pill(x, y, W)
                    c.put(x + 2, y, "▸", WHITE)
                elif hov:
                    c.fill(x, y, W, 1, PANEL)
                c.put(x + 4, y, name, WHITE if on else TEXT, bold=on)
                c.hit(x, y, W, f"row{i}", 1 + loose)
                if v is None:
                    c.right(R - 1, y, "—", DIM)
                elif show is None:
                    text = "ВКЛ" if v else "ВЫКЛ"
                    c.badge(R - len(text) - 2, y, text, GOOD if v else DIM)
                    c.hit(R - 6, y, 6, f"flip{i}")
                else:
                    text = show(v)
                    at = min(range(len(vals)), key=lambda q: abs(vals[q] - v))
                    c.right(R - 1, y, text, WHITE if on else TEXT, bold=on)
                    X = R - 35
                    for q in range(14):
                        here = q == round(at / (len(vals) - 1) * 13)
                        tone = ARCH(q / 40) if q / 13 < at / (len(vals) - 1) else lerp(BG, MUTED, 0.6)
                        c.put(X + q, y, "●" if here else "━", WHITE if here else tone)
                        c.hit(X + q, y, 1, f"pick{i}:{round(q / 13 * (len(vals) - 1))}")
                    if on:
                        c.put(X - 2, y, "◂", WHITE if at else MUTED)
                        c.put(X + 15, y, "▸", WHITE if at < len(vals) - 1 else MUTED)
                    c.hit(X - 3, y, 3, f"less{i}")
                    c.hit(X + 14, y, 3, f"more{i}")
                if on:
                    chosen = hint
                if loose:
                    c.put(x + 4, y + 1, cut(hint, W - 4), DIM if on else MUTED)
                y += 1 + loose
                i += 1
            y += gap
        c.quiet.append((0, 4, c.w, y - 3))
        if not loose:
            for q, l in enumerate(wrap(chosen, W - 4)[:2]):
                c.put(x + 4, c.h - 5 + q, l, DIM)
            c.quiet.append((0, c.h - 6, c.w, 4))

    def change(self, i, way, to=None):
        k, n, vals, *_ = OPTIONS[i]
        self.row = i
        v = self.value(k)
        if v is None:
            return
        at = min(range(len(vals)), key=lambda q: abs(vals[q] - v))
        new = vals[
            to if to is not None else 1 - at if len(vals) == 2 else max(0, min(len(vals) - 1, at + way))
        ]
        if new == v:
            return
        if k in self.prefs:
            self.prefs[k] = new
            save_prefs(self.prefs)
            self.key_ = None
            return
        self.pending[k] = new
        self.push = time.time() + 0.5
        self.key_ = None

    def send(self):
        """Saves changed settings half a second after the last key press."""
        if self.pending and time.time() > self.push and not self.d.busy:
            todo = dict(self.pending)

            def after():
                self.d.settings = dict(self.d.settings, **self.d.ask_settings())
                self.d.version += 1
                for k, v in todo.items():
                    if self.pending.get(k) == v:
                        del self.pending[k]

            self.d.command("Сохранение…", "set", *(f"{k}={v}" for k, v in todo.items()), after=after)

    # ── screen 5: the journal ──
    def story(self):
        """phases.jsonl in plain words: (at, sign, colour, title, text)."""
        out = []
        n = {q["at"]: q["n"] for q in self.d.cycles}
        best = 0
        for r in self.d.rows:
            p = r["phase"]
            at = r["at"]
            part = r.get("interrupted")
            sec = lasted(r["seconds"]) if "seconds" in r else ""
            col = PHASE[p][1].main if p in PHASE else TEXT
            if p == "start":
                out.append((at, "▶", GOOD, "Запуск", ""))
            elif p == "stop":
                calm = r["why"] in CALM
                out.append((at, "■", DIM if calm else BAD, "Остановка", r["why"]))
            elif p == "unplugged" and not part:
                out.append((at, "⏻", ALONE.main, "Питание отключено", "ожидание подключения"))
            elif p == "plugged":
                text = f"автономная работа {sec}, отдано {num(r['mah'])} мА·ч"
                out.append((at, "⏻", GOOD, "Питание подключено", text))
            elif p == "died":
                out.append((at, "⏻", BAD, "Ноутбук выключился", f"автономная работа {sec}"))
            elif part:
                name = {"unplugged": "Работа от батареи"}.get(p) or PHASE.get(p, ("Этап",))[0]
                end = "а" if name[-1] in "аи" else ""
                text = f"прерван{end} через {sec}" + (f", {num(r['mah'])} мА·ч" if r.get("mah") else "")
                out.append((at, "·", MUTED, name, text))
            elif p == "discharge":
                top = r["mah"] > best
                best = max(best, r["mah"])
                out.append((
                    at,
                    "↓",
                    col,
                    f"Разряд, цикл {n.get(at, r['cycle'])}",
                    f"отдано {num(r['mah'])} мА·ч за {sec}, {num(r['mah'] / max(1, r['seconds']) * 3600)} мА,"
                    f" {r['temp']} °C"
                    + ("   ★ лучший результат" if top and len(n) > 1 else "")
                    + ("" if model.whole(r) else "; " + r["why"]),
                ))
            elif p == "charge":
                out.append((
                    at,
                    "↑",
                    col,
                    "Дозаряд" if r.get("top_up") else "Заряд",
                    f"принято {num(r['mah'])} мА·ч за {sec}"
                    + (f", прерываний {r['pauses']}" if r.get("pauses") else ""),
                ))
            elif p == "balance":
                out.append((
                    at,
                    "≈",
                    col,
                    "Балансировка",
                    f"{sec}, принято {num(r['mah'])} мА·ч, разброс {max(r['cells']) - min(r['cells'])} мВ",
                ))
            elif p in PHASE:
                out.append((
                    at,
                    "·",
                    MUTED,
                    "Выдержка",
                    (
                        f"{sec}, в покое {volts(r['cells'], 3)} В, разброс"
                        f" {max(r['cells']) - min(r['cells'])} мВ"
                    ),
                ))
        return out

    def journal(self, c, t):
        self.cached(
            c, "journal", (self.d.version, c.w, c.h, self.scroll), 3, c.h - 3, lambda: self.draw_journal(c)
        )

    def draw_journal(self, c):
        lines_ = []
        last = ""
        w = c.w - 6
        for at, ic, col, title, text in self.story():
            if at[:10] != last:
                last = at[:10]
                lines_ += [None] * bool(lines_) + [(day(at), None)]
            for i, l in enumerate(wrap(text, w - 36) or [""]):
                lines_.append(
                    (at[11:16] if not i else "", ic if not i else " ", col, title if not i else "", l)
                )
        room = c.h - 9
        self.scroll = max(0, min(self.scroll, len(lines_) - room))
        end = len(lines_) - self.scroll
        y = 4
        if not lines_:
            c.center(c.h // 2, "Записей нет", MUTED)
        seen = lines_[max(0, end - room) : end]
        if seen and (seen[0] is None or seen[0][1] is not None):
            # the day stays in sight
            seen[0] = next(l for l in lines_[max(0, end - room) :: -1] if l and l[1] is None)
        for i, l in enumerate(seen):
            if l is None:
                continue
            if l[1] is None:
                c.heading(3, y + i, w, l[0])
                continue
            tm, ic, col, title, text = l
            c.put(4, y + i, tm, MUTED)
            c.put(11, y + i, ic, col, bold=True)
            c.put(14, y + i, title, col if ic not in "· " else DIM)
            star = text.find("★")
            c.put(36, y + i, text if star < 0 else text[:star], TEXT if ic not in "· " else MUTED)
            if star >= 0:
                c.put(36 + star, y + i, text[star:], GOOD)
        c.quiet.append((0, y, c.w, len(seen) + 1))
        c.quiet.append((0, c.h - 5, c.w, 3))
        if self.scroll:
            c.right(c.w - 3, 4, f"↓ ещё {self.scroll}", MUTED)
        c.put(3, c.h - 4, "Файлы журнала: " + LOG, MUTED)

    # ── keys and mouse ──
    def go(self, i):
        if i != self.tab:
            self.before, self.tab = self.tab, i
            self.tab_at = self.chart_at = time.time()
            self.scroll = self.sel = 0
            self.key_ = None

    def key(self, k):
        k = {"й": "q", "Й": "q", "Q": "q"}.get(k, k)
        step = {"up": -1, "down": 1, "pgup": -10, "pgdn": 10}.get(k)
        tab = self.tab
        self.d.error = "" if k not in ("move",) else self.d.error
        if k in ("q", "ctrl-c"):
            self.quit = True
        elif k == "space":
            self.d.toggle()
        elif k in ("1", "2", "3", "4", "5"):
            self.go(int(k) - 1)
        elif k[:3] == "tab" and k[3:]:
            self.go(int(k[3:]))
        elif k == "tab" or k == "right" and tab != 3:
            self.go((tab + 1) % 5)
        elif k == "backtab" or k == "left" and tab != 3:
            self.go((tab - 1) % 5)
        elif k in ("left", "right", "enter") and tab == 3:
            self.change(self.row, -1 if k == "left" else 1)
        elif k[:4] == "view":
            self.view = int(k[4:])
        elif k[:4] == "span":
            self.span = int(k[4:])
        elif k[:6] == "metric":
            self.metric = int(k[6:])
            self.chart_at = time.time()
        elif k[:3] == "cyc":
            self.sel = int(k[3:])
        elif k[:3] == "row":
            self.row = int(k[3:])
        elif k[:4] in ("less", "more", "flip"):
            self.change(int(k[4:]), -1 if k[:4] == "less" else 1)
        elif k[:4] == "pick":
            i, q = map(int, k[4:].split(":"))
            self.change(i, 0, q)
        elif k in ("wheelup", "wheeldown") and tab == 0:
            self.span = max(0, min(2, self.span + (1 if k == "wheeldown" else -1)))
        elif k in ("+", "=", "-") and tab == 0:
            self.span = max(0, min(2, self.span + (1 if k == "-" else -1)))
        elif k in ("wheelup", "wheeldown"):
            self.key("up" if k == "wheelup" else "down")
        elif k == "home" and tab == 2:
            self.sel = 0
        elif k == "end" and tab == 2:
            self.sel = 10**6
        elif step and tab == 0:
            self.view = (self.view + (step > 0) - (step < 0)) % len(VIEWS)
        elif step and tab == 1:
            self.metric = (self.metric + (step > 0) - (step < 0)) % len(METRICS)
            self.chart_at = time.time()
        elif step and tab == 2:
            self.sel = max(0, self.sel + step)
        elif step and tab == 3:
            self.row = (self.row + (step > 0) - (step < 0)) % len(OPTIONS)
        elif step and tab == 4:
            self.scroll -= step * 2


KEYS = {
    "\x1b[A": "up",
    "\x1b[B": "down",
    "\x1b[C": "right",
    "\x1b[D": "left",
    "\x1bOA": "up",
    "\x1bOB": "down",
    "\x1bOC": "right",
    "\x1bOD": "left",
    "\x1b[5~": "pgup",
    "\x1b[6~": "pgdn",
    "\x1b[H": "home",
    "\x1b[F": "end",
    "\x1b[Z": "backtab",
    "\x1b[I": "focus",
    "\x1b[O": "blur",
    " ": "space",
    "\t": "tab",
    "\r": "enter",
    "\n": "enter",
    "\x03": "ctrl-c",
}
TOKEN = re.compile(r"\x1b\[<(\d+);(\d+);(\d+)([Mm])|\x1b\[[0-?]*[ -/]*[@-~]|\x1bO.|\x1b|.", re.S)


def keys(text, app, hits):
    """Keys, and what lies under the mouse as if it were a key."""
    for m in TOKEN.finditer(text):
        if m.group(4):
            b, x, y = int(m.group(1)), int(m.group(2)) - 1, int(m.group(3)) - 1
            app.mouse = (x, y)
            app.hover = next(
                (k for hx, hy, w, h, k in reversed(hits) if hx <= x < hx + w and hy <= y < hy + h), None
            )
            if b in (64, 65):
                yield "wheelup" if b == 64 else "wheeldown"
            elif b == 0 and m.group(4) == "M" and app.hover:
                yield app.hover
        elif m.group() in KEYS:
            yield KEYS[m.group()]
        elif len(m.group()) == 1 and m.group() != "\x1b":
            yield m.group()


def read(path):
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return ""


SCREENS = os.environ.get("BW_SCREENS", "/sys/class/drm/card*-*/dpms")


def visible():
    """Nothing is drawn while the window is in the tray or the screen is off (lid closed): that would only warm the
    laptop."""
    if read(VISIBLE)[:1] == "0":
        return False
    on = [read(p).strip() for p in glob.glob(SCREENS)]
    return not on or "On" in on


ON, OFF = (
    "\x1b[?1049h\x1b[?25l\x1b[?7l\x1b[?1003h\x1b[?1006h\x1b[?1004h\x1b[2J",
    "\x1b[?1004l\x1b[?1006l\x1b[?1003l\x1b[?7h\x1b[?25h\x1b[?1049l",
)


def run():
    d = Data()
    app = App(d, "--quiet" not in sys.argv)
    old = termios.tcgetattr(0)
    size = lambda: tuple(os.get_terminal_size(1))
    c = Canvas(*size())
    front = seen = True
    look = due = drawn = 0

    def out(b):
        b = memoryview(b.encode())
        while b:
            b = b[os.write(1, b) :]

    signal.signal(signal.SIGHUP, lambda *a: sys.exit(0))
    signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))
    try:
        tty.setcbreak(0)
        out(ON)
        d.start()
        while not app.quit:
            now = time.time()
            if now > look:
                seen = visible()
                look = now + 0.4
            if now >= due:
                if seen:
                    if (c.w, c.h) != size():
                        c = Canvas(*size())
                        app.key_ = None
                        app.cache.clear()
                        out("\x1b[2J")
                    try:
                        app.draw(c, now)
                    except Exception as e:
                        c.clear()
                        app.key_ = None
                        c.center(
                            c.h // 2 - 1,
                            cut(f"Ошибка отображения: {type(e).__name__}: {e}", c.w - 4),
                            BAD,
                        )
                        c.center(
                            c.h // 2 + 1,
                            cut(
                                "На выполнение циклов это не влияет. 1–5: другой раздел, Q: закрыть", c.w - 4
                            ),
                            DIM,
                        )
                    buf = [f"\x1b[{y + 1};{x + 1}H{r}" for y, x, r in c.changes()]
                    if buf:
                        out("\x1b[?2026h" + "".join(buf) + "\x1b[?2026l")
                moving = now - app.t0 < 1.4 or now - max(app.tab_at, app.chart_at) < 0.7
                drawn = now
                due = now + (
                    0.5
                    if not seen
                    else 1 / 20 if moving and app.lively else 1 / app.fps if front else 1 / min(5, app.fps)
                )
            app.send()
            if select.select([0], [], [], max(0, due - time.time()))[0]:
                data = os.read(0, 8192)
                if not data:
                    break
                for k in keys(data.decode("utf-8", "replace"), app, list(c.hits)):
                    if k in ("focus", "blur"):
                        front = k == "focus"
                        app.hover = app.hover if front else None
                        app.mouse = app.mouse if front else (-1, -1)
                    else:
                        app.key(k)
                due = min(due, max(time.time(), drawn + 0.04)) if seen else due
    except (OSError, KeyboardInterrupt):
        pass  # the terminal is gone: the window was closed
    finally:
        d.close()
        try:
            out(OFF)
            termios.tcsetattr(0, termios.TCSADRAIN, old)
        except (OSError, termios.error):
            pass
        os._exit(0)


def loaded():
    d = Data()
    d.want_watch = False
    d.records()
    d.history()
    return d


def offscreen(tab, w=135, h=38, live=None, t=None, d=None, **state):
    """One finished frame without a terminal (tests, pictures)."""
    d = d or loaded()
    d.poll()
    d.settings = dict(
        cycles=0,
        discharge_to_mv=3300,
        rest_empty_min=20,
        rest_full_min=20,
        balance_min=0,
        temp_max=40,
        siren=0,
        resume=1,
    )
    t = t or time.time()
    if live:
        d.live = live
        d.active = live["phase"] != "idle"
    a = App(d, False)
    a.tab = a.before = tab
    c = Canvas(w, h)
    for k, v in state.items():
        setattr(a, k, v)
    a.draw(c, t)
    return c


def self_test():
    now = time.time()
    d = loaded()
    shot = lambda *a, **k: offscreen(*a, d=d, **k)
    L = dict(
        t=now,
        ac=1,
        state=0,
        remain=100,
        volt=11900,
        full=0,
        cur=0,
        temp=22,
        cells=[3940, 4096, 3870],
        cycle=3,
        since=now - 60,
        planned=1200,
        part=None,
        settings={},
    )
    n = 0
    for w, h in ((84, 24), (90, 28), (100, 30), (112, 33), (135, 38), (150, 41), (210, 58), (40, 10)):
        for ph, cur, cyc in (
            ("idle", 0, 0),
            ("idle", 900, 0),
            ("discharge", -540, 3),
            ("charge", 900, 3),
            ("charge", 900, 0),
            ("rest_first", 0, 0),
            ("rest_empty", 0, 3),
            ("rest_full", 0, 3),
            ("balance", 30, 3),
            ("unplugged", -700, 0),
            ("cooling", 0, 3),
        ):
            shot(
                0,
                w,
                h,
                dict(
                    L,
                    phase=ph,
                    cur=cur,
                    cycle=cyc,
                    ac=int(ph != "unplugged"),
                    planned=1200 if "rest" in ph else None,
                    part=dict(mah=12.0),
                ),
            )
            n += 1
        for m in range(len(METRICS)):
            shot(1, w, h, dict(L, phase="charge"), metric=m, mouse=(w // 2, h - 9))
            n += 1
        for k in range(len(VIEWS)):
            shot(0, w, h, dict(L, phase="charge"), view=k, span=k % 3, mouse=(w // 2, h - 7))
            shot(0, w, h, dict(L, phase="charge"), mouse=(6 + k * 12, 9))
            n += 2
        for i in (0, 4, 10):
            shot(3, w, h, dict(L, phase="charge"), row=i)
            shot(2, w, h, dict(L, phase="charge"), sel=i)
            shot(4, w, h, dict(L, phase="charge"), scroll=i * 9)
            n += 3
    print(f"ok, {n} frames")


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        self_test()
    elif "--text" in sys.argv:
        a = sys.argv[sys.argv.index("--text") + 1 :]
        print("\n".join("".join(r).rstrip() for r in offscreen(int(a[0]) - 1, *map(int, a[1:3])).ch))
    elif not sys.stdin.isatty():
        sys.exit("Требуется терминал. Окно программы открывает команда battery-workout-app")
    else:
        run()
