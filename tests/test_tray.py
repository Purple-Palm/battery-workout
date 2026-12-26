"""Checks the icon, the window and the notifications in an invisible KDE session of its own (own home, bus, screen and a fake
tool): the desktop, the settings and the battery of the user are not touched. Needs KWin of KDE Plasma; test_ui.py does not.
python3 test_tray.py [1|2]: one of the halves; without a number both at the same time (about 30 s)."""

import json, os, re, shutil, signal, subprocess, sys, tempfile, threading, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG = "/var/log/battery-workout"
BUS = """<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig><type>session</type><listen>unix:tmpdir=/tmp</listen><auth>EXTERNAL</auth>
<policy context="default"><allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/><allow own="*"/></policy>
</busconfig>"""
if "NEST" not in os.environ:  # outside: build the session and start this file in it
    jobs = []
    for n in sys.argv[1:] or "12":
        d = tempfile.mkdtemp(prefix="bw-tray-")
        s = d + "/home/.local/share"
        os.makedirs(d + "/rt", 0o700)
        os.chmod(d, 0o755)
        open(d + "/bus.conf", "w").write(BUS)
        for a, b in (
            ("battery-workout.desktop", "applications"),
            ("batteryworkout.svg", "icons/hicolor/scalable/apps"),
        ):
            os.makedirs(f"{s}/{b}", exist_ok=True)
            shutil.copy(f"{ROOT}/share/{a}", f"{s}/{b}")
        open(d + "/inner", "w").write(
            f"#!/bin/sh\nexec {sys.executable} -B {os.path.abspath(__file__)} {n}\n"
        )
        os.chmod(d + "/inner", 0o755)
        env = dict(
            PATH="/usr/local/bin:/usr/bin",
            LANG="en_US.UTF-8",
            HOME=d + "/home",
            XDG_RUNTIME_DIR=d + "/rt",
            XDG_CURRENT_DESKTOP="KDE",
            XDG_SESSION_TYPE="wayland",
            NEST=d,
        )
        if os.path.exists("/usr/lib/qt6/plugins/platformthemes/KDEPlasmaPlatformTheme6.so"):
            env.update(
                KDE_FULL_SESSION="true", KDE_SESSION_VERSION="6"
            )  # KWin alone would crash if it was told so
        kwin = (
            "kwin_wayland --virtual --width 1366 --height 768 --no-lockscreen --no-global-shortcuts --socket"
            " bw-test"
        )
        jobs.append((
            d,
            subprocess.Popen(
                ["timeout", "-k", "3", "58", "dbus-run-session", f"--config-file={d}/bus.conf", "--"]
                + [*kwin.split(), "--exit-with-session", d + "/inner"],
                env=env,
                stdout=open(d + "/out", "w"),
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
            ),
        ))
    bad = 0
    for d, p in jobs:
        p.wait()
        t = open(d + "/out", errors="replace").read()
        print("\n".join(re.findall(r"^(?:PASS|FAIL|Traceback|  File|\w+Error).*", t, re.M)))
        bad |= "the end" not in t or "FAIL" in t
        shutil.rmtree(d, ignore_errors=True)
    print("не прошло" if bad else "всё прошло")
    sys.exit(bad)

from PyQt6.QtCore import QCoreApplication, QObject, pyqtClassInfo, pyqtProperty, pyqtSignal, pyqtSlot
from PyQt6.QtDBus import QDBusConnection, QDBusInterface

N = os.environ["NEST"]
HOME = os.environ["HOME"]
app = QCoreApplication([])
bus = QDBusConnection.sessionBus()
items = []
said = []
wrong = []
told = []


@pyqtClassInfo("D-Bus Interface", "org.kde.StatusNotifierWatcher")
class Panel(QObject):
    """As much of a panel as an icon needs to believe in it."""

    StatusNotifierItemRegistered = pyqtSignal(str)
    StatusNotifierHostRegistered = pyqtSignal()
    StatusNotifierItemUnregistered = pyqtSignal(str)

    @pyqtSlot(str)
    def RegisterStatusNotifierItem(self, v):
        items.append(v)

    @pyqtSlot(str)
    def RegisterStatusNotifierHost(self, v):
        pass

    @pyqtProperty(bool)
    def IsStatusNotifierHostRegistered(self):
        return True

    @pyqtProperty(int)
    def ProtocolVersion(self):
        return 0


@pyqtClassInfo("D-Bus Interface", "org.freedesktop.Notifications")
class Notes(QObject):
    """Writes down what it is told to show."""

    ActionInvoked = pyqtSignal("uint", str)

    @pyqtSlot(str, "uint", str, str, str, "QStringList", "QVariantMap", int, result="uint")
    def Notify(self, name, old, icon, title, text, buttons, hints, wait):
        told.append(dict(title=title, text=text, icon=icon, buttons=buttons, hints=hints))
        return 7


@pyqtClassInfo("D-Bus Interface", "org.test.Sink")
class Sink(QObject):
    @pyqtSlot(str)
    def take(self, v):
        said.append(v)


panel, sink, notes = Panel(), Sink(), Notes()
X = QDBusConnection.RegisterOption
for path, thing, what, name in (
    (
        "/StatusNotifierWatcher",
        panel,
        X.ExportAllSlots | X.ExportAllSignals | X.ExportAllProperties,
        "org.kde.StatusNotifierWatcher",
    ),
    ("/", sink, X.ExportAllSlots, "org.test.Sink"),
    (
        "/org/freedesktop/Notifications",
        notes,
        X.ExportAllSlots | X.ExportAllSignals,
        "org.freedesktop.Notifications",
    ),
):
    bus.registerObject(path, thing, what)
    bus.registerService(name)


def spin(sec, until=lambda: False):
    end = time.time() + sec
    while time.time() < end and not until():
        app.processEvents()
        time.sleep(0.02)


def js(code, k=[0]):
    k[0] += 1
    said.clear()
    s = QDBusInterface("org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting", bus)
    p = f"{N}/probe{k[0]}.js"
    open(p, "w").write(
        "function tell(v) { callDBus('org.test.Sink', '/', 'org.test.Sink', 'take', JSON.stringify(v));"
        " }\nconst our = workspace.windowList().filter(w => w.normalWindow);\n"
        + code
    )
    s.call("loadScript", p, p)
    s.call("start")
    spin(3, lambda: said)
    s.call("unloadScript", p)
    return json.loads(said[0]) if said else None


def windows():
    for _ in range(3):
        v = js(
            "tell(our.map(w => ({title: w.caption, file: w.desktopFileName, size: [w.frameGeometry.width,"
            " w.frameGeometry.height], active: workspace.activeWindow === w})))"
        )
        if v is not None:
            return v
    return []


def call(*a):
    """busctl --user call, in the background: the test itself may have to answer. Returns what it has printed, or None."""
    p = subprocess.Popen(
        ["busctl", "--user", "--json=short", "call", "--", *a],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    spin(5, lambda: p.poll() is not None)
    out, err = p.communicate(timeout=1)
    wrong.append(err.strip())
    return None if p.returncode else out


def click():
    call(items[-1], "/StatusNotifierItem", "org.kde.StatusNotifierItem", "Activate", "ii", "0", "0")


def choose(word):
    """Clicks an entry of the menu of the icon."""
    menu = items[-1], "/MenuBar", "com.canonical.dbusmenu"
    found = re.search(
        r'\[(\d+),\{[^{}]*(?:\{[^{}]*\}[^{}]*)*?"label":\{"type":"s","data":"' + word,
        call(*menu, "GetLayout", "iias", "0", "-1", "0") or "",
    )
    return found and call(*menu, "Event", "isvu", found[1], "clicked", "s", "", "0") is not None


def ask(*a):
    return call("org.cactus.BatteryWorkout", "/app", "org.cactus.BatteryWorkout", *a) is not None


def read(p):
    try:
        with open(p) as f:
            return f.read()
    except OSError:
        return ""


def check(name, ok, note=""):
    print("PASS" if ok else "FAIL", name, "" if ok else note, flush=True)


state = dict(
    ac=1,
    state=0,
    remain=100,
    volt=11930,
    full=0,
    cur=900,
    temp=24,
    cells=[3954, 4102, 3902],
    cycle=9,
    since=time.time(),
    planned=None,
    part=dict(mah=37.0),
    settings=dict(cycles=0, discharge_to_mv=3300),
    phase="charge",
)


def engine():
    while True:
        open(N + "/run/n", "w").write(json.dumps(dict(state, t=time.time())))
        os.replace(N + "/run/n", N + "/run/state.json")
        time.sleep(0.3)


for v in ("run", "log", "bin"):
    os.mkdir(f"{N}/{v}")
for v in ("phases.jsonl", "samples.csv", "curves.jsonl"):
    os.path.exists(f"{LOG}/{v}") and shutil.copyfile(f"{LOG}/{v}", f"{N}/log/{v}")
open(f"{N}/bin/tool", "w").write(
    f'#!/bin/sh\necho "$@" >> {N}/calls\n[ "$1" = settings ] && echo "{{}}"\nexit 0\n'
)
os.chmod(f"{N}/bin/tool", 0o755)
open(f"{N}/calls", "w").close()
os.chmod(f"{N}/calls", 0o666)
threading.Thread(target=engine, daemon=True).start()
env = dict(
    os.environ,
    PATH=f"{N}/bin:" + os.environ["PATH"],
    BW_TOOL=f"{N}/bin/tool",
    BW_RUN=f"{N}/run",
    BW_LOG=f"{N}/log",
    PYTHONDONTWRITEBYTECODE="1",
)


def run(*a):
    return subprocess.Popen([sys.executable, "-B", ROOT + "/lib/tray.py", *a], env=env)


def one():
    return len(windows()) == 1


opened = lambda: os.path.exists(os.environ["XDG_RUNTIME_DIR"] + "/battery-workout-visible")
stopped = lambda: "stop" in read(N + "/calls")
titles = lambda: [v["title"] for v in told]

if sys.argv[1] == "1":
    t = run()
    spin(12, one)
    spin(1)
    q = windows()
    check(
        "one window with our name, size and focus",
        len(q) == 1
        and q[0]["title"] == "Battery Workout"
        and q[0]["file"] == "battery-workout"
        and q[0]["size"][0] == 1231
        and q[0]["active"],
        q,
    )
    check("one icon in the tray", len(items) == 1, items)
    check("the installer can tell that the window is open", opened())
    click()
    spin(4, lambda: not windows())
    check("a click on the icon hides the active window", not windows() and not opened() and t.poll() is None)
    click()
    spin(5, one)
    q = windows()
    check("a click brings it back", len(q) == 1 and q[0]["active"] and opened(), q)
    js("our.forEach(w => { w.frameGeometry = {x: 10, y: 10, width: 1000, height: 600}; }); tell(1)")
    spin(1)
    js("our.forEach(w => w.closeWindow()); tell(1)")
    spin(5, lambda: not windows())
    check(
        "closing removes only the window",
        not windows() and not opened() and t.poll() is None and len(items) == 1,
    )
    check("... and the cycles go on", not stopped())
    check("the menu opens a new one", choose("Открыть"), wrong[-1])
    spin(6, one)
    spin(0.5)
    q = windows()
    check("... in the old size", len(q) == 1 and q[0]["size"] == [1000, 600], q)
    r = run()
    r.wait(10)
    spin(1)
    check("a second start opens no second one", one() and len(items) == 1 and t.poll() is None)
    js("our.forEach(w => w.closeWindow()); tell(1)")
    spin(5, lambda: not windows())
    r = run()
    r.wait(10)
    spin(5, one)
    check("... but the first one, if there is none", one() and len(items) == 1)
    check("it answers before it goes", ask("quit"), wrong[-1])
    spin(5, lambda: t.poll() is not None)
    check("leaving for good", t.poll() == 0, t.poll())
    spin(0.5)
    check("... no icon, no window, nothing left", not windows() and not opened(), windows())
    check("... and the cycles still go on", not stopped())
else:
    t = run("--tray")
    spin(6, lambda: items)
    spin(1)
    check("--tray: an icon without a window", len(items) == 1 and not windows() and t.poll() is None)
    check("it will start after login", "--tray" in read(HOME + "/.config/autostart/battery-workout.desktop"))
    r = run("--tray")
    r.wait(10)
    spin(1)
    check("a second --tray changes nothing", not windows() and len(items) == 1)
    check("silent while nothing happens", not told, told)
    state.update(phase="unplugged", ac=0, cur=-700)
    spin(5, lambda: told)
    check(
        "tells that the charger is gone, without a sound",
        titles() == ["Питание отключено"] and told[0]["hints"].get("suppress-sound") is True,
        told,
    )
    spin(4)
    check("... once", len(told) == 1, told)
    notes.ActionInvoked.emit(7, "default")
    spin(6, one)
    check("a click on it opens the window", one())
    js("our.forEach(w => w.closeWindow()); tell(1)")
    state.update(phase="charge", ac=1, cur=900)

    def stop(why):
        open(N + "/log/phases.jsonl", "a").write(
            json.dumps(dict(at="2026-12-25 16:00:00", cycle=9, phase="stop", why=why), ensure_ascii=False)
            + "\n"
        )

    stop("остановлено вручную")
    spin(4)
    check("silent about a stop by hand", "Циклы остановлены" not in titles(), told)
    stop("батарея нагрелась до 41 °C")
    spin(5, lambda: "Циклы остановлены" in titles())
    check("tells about a stop because of trouble", told[-1]["text"] == "Батарея нагрелась до 41 °C", told)
    n = len(told)
    os.makedirs(HOME + "/.config", exist_ok=True)
    open(HOME + "/.config/battery-workout.json", "w").write('{"animation": 1, "autostart": 0, "notify": 0}')
    state.update(phase="unplugged", ac=0)
    spin(4)
    check("no notifications when they are switched off", len(told) == n, told)
    open(N + "/bin/sudo", "w").write("#!/bin/sh\necho 'Не загружен модуль' >&2\nexit 1\n")
    os.chmod(N + "/bin/sudo", 0o755)
    check("the menu has an entry that stops the cycles", choose("Остановить циклы"), wrong[-1])
    spin(5, lambda: len(told) > n)
    check(
        "... and if that does not work out, the reason is told",
        told[-1]["title"] == "Не удалось остановить циклы" and told[-1]["text"] == "Не загружен модуль",
        told,
    )
    os.remove(N + "/bin/sudo")
    os.kill(t.pid, signal.SIGKILL)
    t.wait()
    t = run()
    spin(8, one)
    check("it starts again after a crash", one())
    choose("Выход")
    spin(5, lambda: t.poll() is not None)
    check("leaving from the menu", t.poll() == 0 and not windows(), t.poll())
    check("the cycles go on", not stopped())
print("the end", flush=True)
