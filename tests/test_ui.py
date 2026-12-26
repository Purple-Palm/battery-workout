"""Drives the real window with keys and the mouse, without a screen and with a fake tool in place of the program: the battery,
the desktop and the settings of the user are not touched.
python3 test_ui.py [1|2]: one of the halves, they can run at the same time; without a number both."""

import json, os, re, shutil, subprocess, sys, tempfile, threading, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
half = sys.argv[1:]
if not half:
    sys.exit(max(q.wait() for q in [subprocess.Popen([sys.executable, "-B", __file__, n]) for n in "12"]))
d = tempfile.mkdtemp()
calls = d + "/calls"
bad = []
[os.makedirs(d + v) for v in ("/run", "/home", "/log")]
open(calls, "w").close()
os.chmod(calls, 0o666)
os.chmod(d, 0o755)
rows = [dict(at="2026-12-26 00:00:00", cycle=0, phase="start")]
for i in range(1, 15):
    rows += [
        dict(
            at=f"2026-12-26 {i:02d}:00:00",
            cycle=i,
            phase="discharge",
            seconds=600,
            mah=90 + i * 1.5,
            wh=1,
            why="-",
            started=True,
            before=[3940, 4100, 3880],
            ohm=[0.2, 0.17, 0.22],
            end=[3300, 3800, 3400],
            temp=22,
        ),
        dict(
            at=f"2026-12-26 {i:02d}:20:00",
            cycle=i,
            phase="rest_empty",
            seconds=1200,
            cells=[3850, 4040, 3800],
            temp=22,
        ),
    ]
open(d + "/log/phases.jsonl", "w").write("\n".join(map(json.dumps, rows)) + '\n{"cut by a power lo')
open(d + "/log/curves.jsonl", "w").write(
    "\n".join(
        json.dumps(
            dict(
                at=r["at"],
                cycle=r["cycle"],
                curve=[[s, 3940 - s, 4100 - s // 2, 3880 - s, 530] for s in range(0, 600, 10)],
            )
        )
        for r in rows
        if r["phase"] == "discharge"
    )
)
open(d + "/tool", "w").write(f"""#!/bin/sh
echo "$@" >> {calls}
case $1 in
settings)
    echo '{{"cycles":0,"discharge_to_mv":3300,"rest_empty_min":20,"rest_full_min":20,"balance_min":0,"temp_max":40,'\\
        '"siren":0,"resume":1}}'
    ;;
watch)
    [ -e {d}/broken ] && echo "Не загружен модуль ядра" >&2 && exit 1
    while echo "{{\\"t\\": $(date +%s), \\"ac\\": 1, \\"cur\\": 0, \\"volt\\": 11900, \\"temp\\": 22," \\
        "\\"cells\\": [3940, 4096, 3870]}}"; do sleep 1; done
    ;;
esac
""")
os.chmod(d + "/tool", 0o755)
os.environ.update(
    HOME=d + "/home",
    XDG_RUNTIME_DIR=d + "/run",
    BW_LOG=d + "/log",
    BW_RUN=d + "/run",
    BW_TOOL=d + "/tool",
    QT_QPA_PLATFORM="offscreen",
    QT_SCALE_FACTOR="1",
    DBUS_SESSION_BUS_ADDRESS="unix:path=/nonexistent",  # nobody to register with, nobody to disturb
)
sys.path.insert(0, ROOT + "/lib")
sys.dont_write_bytecode = True
from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt6.QtDBus import QDBusMessage
from PyQt6.QtGui import QKeyEvent, QMouseEvent, QWheelEvent
from PyQt6.QtWidgets import QApplication
import tray, window

qt = QApplication([])
window.SCREENS = d + "/screen*"
K, B = Qt.Key, Qt.MouseButton
NAMES = dict(
    up=K.Key_Up, down=K.Key_Down, left=K.Key_Left, right=K.Key_Right, tab=K.Key_Tab, space=K.Key_Space
)


def check(name, ok, note=""):
    print("PASS" if ok else "FAIL", name, "" if ok else note, flush=True)
    ok or bad.append(name)


def spin(sec, until=lambda: False):
    end = time.time() + sec
    while time.time() < end and not until():
        qt.processEvents()
        time.sleep(0.01)


def win():
    return t.desk.window


def show():
    """Opens the window in its usual size: a computer without a screen has room for the smallest only."""
    t.desk.show()
    win().resize(135 * 9 + 16, 38 * 19 + 16)


def tile(w, h):
    """A desktop with tiles gives the window as many pixels as it likes, whatever the window asks for."""
    win().width, win().height = lambda: w, lambda: h
    win().fit()
    win().frame()


def screen():
    return "\n".join("".join(r).rstrip() for r in win().canvas.ch) if win() else ""


def shown(*words, sec=6):
    """What is on the screen, as soon as all these words are there."""
    spin(0.15)
    spin(sec, lambda: all(v in screen() for v in words))
    return all(v in screen() for v in words)


def key(*names):
    for n in names:
        for what in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
            code = NAMES.get(n, K.Key_unknown)
            qt.sendEvent(
                win(),
                QKeyEvent(
                    what, code, Qt.KeyboardModifier.NoModifier, " " if n == "space" else n * (len(n) == 1)
                ),
            )
        spin(0.05)


def mouse(what, x, y, held=B.NoButton):
    b = win().brush
    p = QPointF(win().x0 + (x + 0.5) * b.w, win().y0 + (y + 0.5) * b.h)
    T = QEvent.Type
    kind = dict(move=T.MouseMove, press=T.MouseButtonPress, release=T.MouseButtonRelease)[what]
    button = B.NoButton if what == "move" else B.LeftButton
    held = B.LeftButton if what == "press" else held
    qt.sendEvent(
        win(), QMouseEvent(kind, p, win().mapToGlobal(p), button, held, Qt.KeyboardModifier.NoModifier)
    )
    spin(0.05)


def click(x, y):
    mouse("move", x, y)
    mouse("press", x, y)
    mouse("release", x, y)


def find(word):
    """Where a word stands on the screen: (column, row)."""
    return next((r.index(word), y) for y, r in enumerate(screen().split("\n")) if word in r)


def called():
    return open(calls).read().split("\n")


def prefs():
    return json.load(open(d + "/home/.config/battery-workout.json"))


def leave():
    """Closes the window with Q on the Russian layout."""
    key("й")
    spin(3, lambda: not win())


def blind():
    """The program where there is no desktop."""
    env = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY", "QT_QPA_PLATFORM")}
    return subprocess.run([sys.executable, ROOT + "/lib/tray.py"], env=env, capture_output=True, text=True)


auto = d + "/home/.config/autostart/battery-workout.desktop"
marker = d + "/run/battery-workout-visible"
os.makedirs(d + "/home/.local/state")
open(d + "/home/.local/state/battery-workout.json", "w").write(
    '{"window": [30, 20, 1100, 640], "verdict": "few"}'
)
if half == ["1"]:
    r = blind()
    check("in a terminal without a desktop it says so", r.returncode == 1 and "сеансе" in r.stderr, r)
    open(d + "/broken", "w").close()
    t = tray.Tray()
    t.start()
    check("it will start after login", "battery-workout-app --tray" in open(auto).read())
    show()
    check("a window, although version 1 kept its place in another way", win() and win().isVisible())
    check("it says why the battery cannot be read", shown("Не загружен модуль ядра"), screen())
    leave()
    os.remove(d + "/broken")
    t.desk.remember(verdict="few")
    open(d + "/log/phases.jsonl", "a").write("\n")
    t.refresh()
    m = QDBusMessage.createSignal("/", window.NOTES, "ActionInvoked")
    m.setArguments([t.desk.said, "default"])
    t.desk.heard(m)
    check("a click on the news about the battery leads to the charts", shown("СОСТОЯНИЕ БАТАРЕИ"), screen())
    leave()
    show()
    check(
        "without cycles: a live reading, the charge of every cell and how long the laptop would last",
        shown("3,940 В", "74 %", "91 %", "67 %", "Обычный режим", "автономной работы", "Запустить"),
        screen(),
    )
    check("the installer can tell that the window is open", os.path.exists(marker))
    mouse("move", 10, 10)
    check(
        "the mouse on a cell tells more about it",
        shown("Ячейка 1", "Слабая ячейка", "200 мОм"),
        screen(),
    )
    click(*find("Графики"))
    check("a click on a tab; a clear rise is recognised", shown("улучшается", "СОСТОЯНИЕ БАТАРЕИ"), screen())
    key("up")
    check("discharge curves", shown("━ лучший"), screen())
    key("3")
    check("table of cycles", shown("26.12 14:00", "ЦИКЛ 14"), screen())
    key("down")
    check("the next cycle", shown("ЦИКЛ 13"), screen())
    key("tab")
    check("settings", shown("Напряжение окончания разряда", "3,30 В"), screen())
    key("down", "right")
    spin(1.5)
    check("a setting is saved once, with one call", called().count("set discharge_to_mv=3350") == 1, called())
    key(*["left"] * 9)
    spin(1.5)
    check(
        "never below the limit",
        "set discharge_to_mv=3200" in called() and not any("=31" in v for v in called()),
        called(),
    )
    n = len(called())
    x, y = find("●")
    mouse("move", x, y)
    mouse("press", x, y)
    [mouse("move", x + i, y + i // 6, B.LeftButton) for i in range(1, 8)]
    mouse("release", x + 7, y + 1)
    spin(0.8, lambda: any(v.startswith("set cycles=") for v in called()))
    sets = [v for v in called()[n - 1 :] if v.startswith("set")]
    check(
        "a slider can be dragged, whatever the mouse passes",
        len([v for v in sets if v.startswith("set cycles=")]) == 1 == sum(v != "settings" for v in sets),
        sets,
    )
    key(*["down"] * 7, "right")
    off = not os.path.exists(auto) and prefs()["autostart"] == 0
    key("right")
    check(
        "icon after login: off and on again",
        off and "--tray" in open(auto).read() and prefs()["autostart"] == 1,
    )
    key("down", "right")
    check("notifications can be switched off", prefs()["notify"] == 0 and not t.desk.stay)
    key("up", "up", "up", "right")
    leave()
    spin(1, lambda: "set temp_max=39" in called() or "set temp_max=40" in called())
    show()
    click(*find("Журнал")) if shown("Журнал") else None
    check("mouse opens the journal", shown("Разряд, цикл", "26 ДЕКАБРЯ"), screen())
    text = screen()
    p = QPointF(400, 400)
    for way in (1, 1, -1):
        qt.sendEvent(
            win(),
            QWheelEvent(
                p, win().mapToGlobal(p), QPoint(), QPoint(0, 120 * way), B.NoButton,
                Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False,
            ),
        )  # fmt: skip
    spin(0.3)
    check("the wheel scrolls it", screen() != text and "ещё" in screen(), screen())
    open(d + "/log/phases.jsonl", "a").write(
        "\n"
        + json.dumps(dict(at="2026-12-27 00:00:00", cycle=99, phase="rest_full", seconds=5, cells=None))
        + "\n"
    )
    check("a broken record does not close the window", shown("На выполнение циклов это не влияет"), screen())
    key("1")
    check("... and the other screens work", shown("3,940 В"), screen())
    tile(60 * 9 + 16, 20 * 19 + 16)
    check(
        "a small tile makes the letters small",
        shown("3,940 В", "Циклы остановлены") and win().canvas.w >= 84 and win().brush.w < 9,
        screen(),
    )
    tile(30 * 9 + 16, 10 * 19 + 16)
    check("a tiny tile says so", shown("Окно слишком маленькое"), screen())
    leave()
    check("Q on the Russian layout closes the window", not win())
    check("… without stopping anything", "stop" not in called(), called())
    check("… and the installer can tell", not os.path.exists(marker))
    helper = lambda: subprocess.run(["pgrep", "-f", d + "/tool"], capture_output=True).stdout
    spin(4, lambda: not helper())
    check("no helper left behind", not helper(), helper())
else:
    state = dict(
        ac=1,
        state=0,
        remain=100,
        volt=11900,
        full=0,
        cur=900,
        temp=24,
        cells=[3940, 4096, 3870],
        cycle=15,
        since=time.time() - 300,
        planned=None,
        part=dict(mah=21.0),
        settings={},
        phase="charge",
    )
    on = True

    def engine():
        while not os.path.exists(d + "/end"):
            if on:
                open(d + "/run/state.new", "w").write(json.dumps(dict(state, t=time.time())))
                os.replace(d + "/run/state.new", d + "/run/state.json")
            time.sleep(0.2)

    threading.Thread(target=engine, daemon=True).start()
    time.sleep(0.4)
    t = tray.Tray()
    t.start()
    tip = t.desk.icon.toolTip()
    check(
        "the icon tells what is going on", re.search(r"\nЗаряд 5:\d\d · цикл 15 · 21 мА·ч · 24 °C$", tip), tip
    )
    check("the menu offers to stop", t.go.text() == "Остановить циклы" and "продолжатся" in t.leave.text())
    show()
    check(
        "running cycles are shown",
        shown("Заряд", "цикл 15", "Остановить", "окно можно закрыть"),
        screen(),
    )
    state.update(phase="discharge", cur=-530, since=time.time())
    check("the phase changes by itself", shown("Разряд", "работает от батареи"), screen())
    open(d + "/log/phases.jsonl", "a").write(
        "\n" + json.dumps(dict(rows[1], at="2026-12-26 20:00:00", cycle=15, mah=140)) + "\n"
    )
    check("a finished discharge is announced", shown("Разряд завершён: 140 мА·ч"), screen())
    state.update(phase="unplugged", ac=0, cur=-700)
    check("without the charger", shown("ожидание питания"), screen())
    n = [0]
    draw = win().app.draw
    win().app.draw = lambda *a: (n.__setitem__(0, n[0] + 1), draw(*a))
    win().hide()
    spin(0.2)
    n[0] = 0
    spin(1.5)
    check("nothing is drawn while hidden in the tray", n[0] == 0, n)
    t.desk.show()
    spin(1)
    check("… and it wakes up again", n[0] > 1, n)
    open(d + "/screen1", "w").write("Off\n")
    spin(1.5)
    n[0] = 0
    spin(1.2)
    quiet = n[0]
    open(d + "/screen1", "w").write("On\n")
    spin(1.5)
    check("nothing is drawn while the screen is off", quiet == 0 and n[0] > 0, (quiet, n))
    click(*find("Остановить"))
    spin(2, lambda: "stop" in called())
    check("the button stops the cycles", "stop" in called(), called())
    on = False
    time.sleep(0.4)
    os.remove(d + "/run/state.json")
    check("stopped cycles are shown", shown("Циклы остановлены", "Запустить", sec=12), screen())
    key("space")
    spin(3, lambda: "start" in called())
    check("space starts them", "start" in called(), called())
    check(
        "... but it does not claim that they run when they do not",
        shown("Циклы не выполняются", sec=12),
        screen(),
    )
    t.refresh()
    check("the menu offers to start", t.go.text() == "Запустить циклы" and t.leave.text() == "Выход")
    n = called().count("stop")
    win().close()
    spin(1, lambda: not win())
    check("closing the window does not stop the cycles", not win() and called().count("stop") == n)
    open(d + "/end", "w").close()
    time.sleep(0.4)
print("the end", flush=True)
shutil.rmtree(d, ignore_errors=True)
os._exit(bool(bad))
