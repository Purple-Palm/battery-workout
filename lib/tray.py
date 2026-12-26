#!/usr/bin/env python3
"""battery-workout-app: the icon in the tray, and the window (ui.py in its own Konsole) whenever it is wanted.

    battery-workout-app          shows the window, opens one if there is none
    battery-workout-app --tray   only the icon (that is how it starts after login)

The icon stays until it is told to go. Closing the window closes only the window; minimising hides it in the tray; a click on the
icon brings it back. Neither the window nor this program has any influence on the cycles: only "Остановить" stops them.
"""

import json, os, signal, subprocess, sys, tempfile, time, traceback
from PyQt6.QtCore import QObject, QProcess, QProcessEnvironment, QRectF, Qt, QTimer, pyqtClassInfo, pyqtSlot
from PyQt6.QtDBus import QDBusConnection, QDBusInterface
from PyQt6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PyQt6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
import model
from ui import CALM, LOG, PHASE, RUN, TOOL, VISIBLE, autostart, clock, load_prefs, num

NAME = "org.cactus.BatteryWorkout"
bus = QDBusConnection.sessionBus()
MEMORY = os.path.expanduser("~/.local/state/battery-workout.json")
KCONF = os.path.expanduser("~/.cache/battery-workout/konsole")
# so this Konsole neither sees nor changes how the user's own Konsole looks
OWN = dict(LANGUAGE="en@batteryworkout:en_US", XDG_CONFIG_HOME=KCONF, XDG_STATE_HOME=KCONF)
HOOK = """
const PID = %d, OLD = %s;
function hook(w) {
    if (!w || w.pid !== PID || !w.normalWindow) return;
    const a = workspace.clientArea(KWin.PlacementArea, w);
    const W = Math.min(OLD ? OLD[2] : 1240, a.width), H = Math.min(OLD ? OLD[3] : 700, a.height);
    const at = (v, lo, room) => Math.round(Math.max(lo, Math.min(v, lo + room)));
    w.frameGeometry = {
        x: at(OLD ? OLD[0] : a.x + (a.width - W) / 2, a.x, a.width - W),
        y: at(OLD ? OLD[1] : a.y + (a.height - H) / 2, a.y, a.height - H),
        width: W, height: H
    };
    const call = (what, v) => callDBus('org.cactus.BatteryWorkout', '/app', 'org.cactus.BatteryWorkout', what, v);
    const tell = () => {
        w.skipTaskbar = w.skipPager = w.skipSwitcher = w.minimized;
        call('hidden', w.minimized);
    };
    w.minimizedChanged.connect(tell);
    w.interactiveMoveResizeFinished.connect(() => {
        const g = w.frameGeometry;
        call('placed', [g.x, g.y, g.width, g.height].map(Math.round).join(','));
    });
    tell();
    workspace.activeWindow = w;
}
workspace.windowList().forEach(hook); workspace.windowAdded.connect(hook);
"""
SHOW = """
for (const w of workspace.windowList()) if (w.pid === %d && w.normalWindow) {
    if (%s && !w.minimized && workspace.activeWindow === w) w.minimized = true;
    else {
        w.minimized = false;
        w.desktops = w.onAllDesktops ? w.desktops : [workspace.currentDesktop];
        workspace.activeWindow = w;
        workspace.raiseWindow(w);
    }
}
"""


def kwin(js, name, keep=False):
    s = QDBusInterface("org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting", bus)
    with tempfile.NamedTemporaryFile(
        "w", suffix=".js", dir=os.environ.get("XDG_RUNTIME_DIR"), delete=False
    ) as f:
        f.write(js)
    s.call("unloadScript", name)
    s.call("loadScript", f.name, name)
    # Runs what is loaded and not running yet. Not /Scripting/ScriptN.run: KWin gives a number twice once an older script
    # is gone, and then the wrong one runs.
    s.call("start")

    def after():
        if not keep:
            s.call("unloadScript", name)
        if os.path.exists(f.name):
            os.remove(f.name)

    QTimer.singleShot(1500, after)


def remember(**new):
    """Reads and changes the few things kept between runs: place of the window, last verdict."""
    try:
        with open(MEMORY) as f:
            d = json.load(f)
        assert isinstance(d, dict)
    except (OSError, ValueError, AssertionError):
        d = {}
    if new and any(d.get(k) != v for k, v in new.items()):
        d.update(new)
        os.makedirs(os.path.dirname(MEMORY), exist_ok=True)
        with open(MEMORY + ".new", "w") as f:
            json.dump(d, f)
        os.replace(MEMORY + ".new", MEMORY)
    return d


def say(title, text):
    """A silent notification."""
    subprocess.Popen(
        [
            "notify-send",
            "-a",
            "Battery Workout",
            "-i",
            "batteryworkout",
            "-h",
            "boolean:suppress-sound:true",
            "-h",
            "string:desktop-entry:battery-workout",
            title,
            text,
        ],
        stdin=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


@pyqtClassInfo("D-Bus Interface", NAME)
class App(QObject):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.term = None
        self.look = None
        self.phase = self.stamp = None
        self.shows = 0
        self.rows = model.lines(os.path.join(LOG, "phases.jsonl"))
        self.gauge = model.Gauge(model.cycles(self.rows))
        for p in model.recent(LOG, 6 * 3600, time.time()):
            self.gauge.feed(p[0], p[2], p[3:-2])
        bus.registerObject("/app", self, QDBusConnection.RegisterOption.ExportAllSlots)
        autostart(load_prefs()["autostart"])
        self.icon = QSystemTrayIcon()
        m = self.menu = QMenu()
        self.a_now = m.addAction("…")
        self.a_now.setEnabled(False)
        m.addSeparator()
        self.a_show = m.addAction("Открыть окно")
        self.a_show.triggered.connect(self.present)
        self.a_go = m.addAction("…")
        self.a_go.triggered.connect(self.toggle)
        m.addSeparator()
        self.a_quit = m.addAction("Выйти")
        self.a_quit.triggered.connect(self.quit)
        self.icon.setContextMenu(m)
        self.icon.activated.connect(
            lambda why: why == QSystemTrayIcon.ActivationReason.Trigger and self.show(True)
        )
        self.refresh()
        self.icon.show()
        self.timer = QTimer()
        self.timer.timeout.connect(self.refresh)
        self.timer.start(3000)

    # ── the window ──
    @pyqtSlot(bool)
    def hidden(self, yes):
        self.seen(not yes)

    @pyqtSlot(str)
    def placed(self, g):
        remember(window=[int(v) for v in g.split(",")])

    @pyqtSlot()
    def present(self):
        self.show(False)

    def seen(self, yes):
        with open(VISIBLE, "w") as f:
            f.write("1" if yes else "0")

    def show(self, toggle):
        self.shows += 1
        if self.term:
            kwin(
                SHOW % (self.term.processId(), "true" if toggle else "false"),
                f"battery-workout-show{self.shows}",
            )
        else:
            self.open()

    def open(self):
        """Konsole gets its own small configuration: our colours for the title bar, and through a private 'translation'
        our name in its title."""
        os.makedirs(KCONF, exist_ok=True)
        self.seen(True)
        with open(os.path.join(KCONF, "konsolerc"), "w") as f:
            f.write("[General]\nConfigVersion=1\n\n[UiSettings]\nColorScheme=BatteryWorkout\n")
        t = self.term = QProcess()
        env = QProcessEnvironment.systemEnvironment()
        back = [f"{k}={env.value(k)}" if env.contains(k) else f"-u{k}" for k in OWN]
        back.sort(key=lambda v: v[0] != "-")  # env wants its options first
        for k, v in OWN.items():
            env.insert(k, v)
        t.setProcessEnvironment(env)
        t.setProcessChannelMode(QProcess.ProcessChannelMode.ForwardedChannels)
        t.finished.connect(self.closed)
        t.errorOccurred.connect(lambda e: self.closed() if e == QProcess.ProcessError.FailedToStart else None)
        old = remember().get("window")
        t.start(
            "setpriv",
            [
                "--pdeathsig",  # without this program nothing could bring a hidden window back
                "TERM",
                "konsole",
                "--separate",
                "--desktopfile",
                "battery-workout",
                "--profile",
                "BatteryWorkout",
                "--hide-menubar",
                "--hide-tabbar",
                "--hide-toolbars",
                "-p",
                "tabtitle=Battery Workout",
                "-qwindowicon",
                "batteryworkout",
                "-qwindowgeometry",
                "{2}x{3}".format(*(old or (0, 0, 1240, 700))),
                "-e",
                "env",
                *back,
                sys.executable,
                os.path.join(HERE, "ui.py"),
            ],
        )
        if t.waitForStarted(5000):
            kwin(HOOK % (t.processId(), json.dumps(old)), "battery-workout", True)
            self.refresh()

    def closed(self, *a):
        """Only the window is gone; the icon and the cycles stay."""
        self.term = None
        QDBusInterface("org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting", bus).call(
            "unloadScript", "battery-workout"
        )
        if os.path.exists(VISIBLE):
            os.remove(VISIBLE)
        self.refresh()

    @pyqtSlot()
    def quit(self):
        self.icon.hide()
        QTimer.singleShot(0, self.leave)

    def leave(self):
        bus.interface().isServiceRegistered(
            NAME
        )  # a round trip over the bus: by now whoever asked has the answer
        if self.term:
            t = self.term
            t.finished.connect(self.app.quit)
            t.terminate()
            QTimer.singleShot(3000, t.kill)
            QTimer.singleShot(4000, self.app.quit)
        else:
            self.app.quit()

    # ── the icon ──
    def state(self):
        try:
            with open(os.path.join(RUN, "state.json")) as f:
                d = json.load(f)
            return d if time.time() - d["t"] < 60 else None
        except (OSError, ValueError, KeyError):
            return None

    def refresh(self):
        d = self.state()
        phase = d["phase"] if d else None
        self.a_go.setText("Остановить циклы" if d else "Запустить циклы")
        self.a_show.setText("Показать окно" if self.term else "Открыть окно")
        self.a_quit.setText("Выйти (циклы продолжатся)" if d else "Выйти")
        if d:
            name, p = PHASE.get(phase, ("…", PHASE["idle"][1]))
            part = d.get("part") or {}
            col = p.main
            self.gauge.feed(d["t"], d["cur"], d["cells"])
            share = self.gauge.share()
            level = min(self.gauge.v) if share is None else share
            head = f"{name}, {clock(time.time() - d['since'])}" + (
                f", цикл {d['cycle']}" if d["cycle"] else ""
            )
            more = (
                f"{num(part['mah'])} мА·ч, " if part.get("mah") else ""
            ) + f"{num(d['volt'] / 1000, 2)} В, {d['temp']} °C"
        else:
            col = (124, 135, 166)
            level = 0.5
            head = "Циклы остановлены"
            more = "Нажмите, чтобы открыть окно"
        self.a_now.setText(head)
        self.icon.setToolTip(f"Battery Workout\n{head}\n{more}")
        look = (col, round(level * 10), phase)
        if look != self.look:
            self.look = look
            self.icon.setIcon(picture(col, level, phase))
        self.news(d, phase)

    @pyqtSlot()
    def toggle(self):
        stop = bool(self.state())
        p = QProcess(self)
        p.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)

        def done(code, how):
            text = bytes(p.readAll()).decode(errors="replace").strip().split("\n")[-1]
            if code or how == QProcess.ExitStatus.CrashExit:
                say(
                    f"Не удалось {'остановить' if stop else 'запустить'} циклы",
                    text or "Подробности: battery-workout log",
                )
            p.deleteLater()
            self.refresh()

        p.finished.connect(done)
        p.start("sudo", ["-n", TOOL, "stop" if stop else "start"])
        QTimer.singleShot(1200, self.refresh)

    # ── what is worth a notification ──
    def news(self, d, phase):
        first = self.stamp is None
        old = self.phase
        self.phase = phase
        try:
            st = os.stat(os.path.join(LOG, "phases.jsonl"))
            now = (st.st_mtime_ns, st.st_size)
        except OSError:
            now = 0
        fresh = now != self.stamp
        self.stamp = now
        n = len(self.rows)
        if fresh:
            self.rows = model.lines(os.path.join(LOG, "phases.jsonl"))
            self.gauge.learn(model.cycles(self.rows))
        tell = say if load_prefs()["notify"] and not first else lambda *a: None
        if phase == "unplugged" and old != "unplugged":
            left = model.reserve(self.rows, model.cycles(self.rows), d, self.gauge)[0]
            tell(
                "Питание отключено",
                ("" if left is None else f"Время автономной работы: ≈ {max(1, left):.0f} мин. ")
                + "После подключения питания циклы продолжатся автоматически.",
            )
        if not fresh:
            return
        for r in self.rows[n:] if n else ():
            if r["phase"] == "stop" and r["why"] not in CALM:
                tell("Циклы остановлены", r["why"][:1].upper() + r["why"][1:] + ".")
        key, text, why = model.verdict(model.judge(model.cycles(self.rows)))
        if key != remember().get("verdict"):
            if key in ("good", "level", "bad"):
                tell(text, why)
            remember(verdict=key)


def picture(color, level, phase, sizes=(22, 32, 44, 64)):
    """The battery of the first screen in 22 pixels: a sharp case, a flat level, and which way the current goes."""
    icon = QIcon()
    for z in sizes:
        px = QPixmap(z, z)
        px.fill(Qt.GlobalColor.transparent)
        q = QPainter(px)
        q.scale(z / 22, z / 22)
        col = QColor(*color)
        dim = QColor(col)
        dim.setAlpha(70)
        r = lambda x, y, w, h, c: q.fillRect(QRectF(x, y, w, h), c)
        r(8, 1, 6, 2, col)
        r(4, 3, 14, 2, col)
        r(4, 19, 14, 2, col)
        r(4, 5, 2, 14, col)
        r(16, 5, 2, 14, col)
        h = round(12 * level * z / 22) * 22 / z
        r(7, 6, 8, 12 - h, dim)
        r(7, 18 - h, 8, h, col)
        if phase in ("charge", "discharge", "balance", "unplugged"):
            path = QPainterPath()
            up = phase in ("charge", "balance")
            for i, (x, y) in enumerate(
                ((12, 6), (8, 12.6), (10.6, 12.6), (10, 18), (14, 11), (11.4, 11))
                if up
                else ((11, 17), (14.5, 12), (12.2, 12), (12.2, 7), (9.8, 7), (9.8, 12), (7.5, 12))
            ):
                path.lineTo(x, y) if i else path.moveTo(x, y)
            path.closeSubpath()
            q.setRenderHint(QPainter.RenderHint.Antialiasing)
            q.setPen(
                QPen(
                    QColor(11, 14, 23),
                    1.6,
                    Qt.PenStyle.SolidLine,
                    Qt.PenCapStyle.FlatCap,
                    Qt.PenJoinStyle.MiterJoin,
                )
            )
            q.setBrush(QColor(255, 255, 255))
            q.drawPath(path)
            q.setPen(Qt.PenStyle.NoPen)
            q.drawPath(path)
        q.end()
        icon.addPixmap(px)
    return icon


def main():
    if "--icon" in sys.argv:  # for install.sh: SVG -> PNG
        from PyQt6.QtGui import QImage
        from PyQt6.QtSvg import QSvgRenderer

        im = QImage(256, 256, QImage.Format.Format_ARGB32)
        im.fill(0)
        q = QPainter(im)
        QSvgRenderer(sys.argv[-2]).render(q)
        q.end()
        im.save(sys.argv[-1])
        return
    app = QApplication(sys.argv)
    app.setApplicationName("battery-workout")
    app.setApplicationDisplayName("Battery Workout")
    app.setDesktopFileName("battery-workout")
    app.setQuitOnLastWindowClosed(False)
    quiet = "--tray" in sys.argv
    if not bus.registerService(NAME):
        if not quiet:
            QDBusInterface(NAME, "/app", NAME, bus).call("present")
        return
    # without this PyQt ends the program at the first mistake in a slot, and the window would go with it
    sys.excepthook = lambda *e: traceback.print_exception(*e)
    a = App(app)
    quiet or a.open()
    wake = QTimer()
    wake.timeout.connect(lambda: None)
    wake.start(500)  # lets Python notice the signals below
    for s in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(s, lambda *_: a.quit())
    app.exec()
    sys.stderr.flush()
    os._exit(0)  # no tidying up: half of the objects would already be gone when Konsole reports its end


if __name__ == "__main__":
    main()
