#!/usr/bin/env python3
"""battery-workout-app: the icon in the tray, and the window whenever it is wanted. window.py makes both, for any desktop.

    battery-workout-app          shows the window
    battery-workout-app --tray   only the icon (that is how it starts after login)

Closing the window leaves the icon. Neither has any influence on the cycles: only "Остановить" stops them.
"""

import json, os, sys, time
from PyQt6.QtCore import QProcess, QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QIcon, QImage, QPainter, QPainterPath, QPen, QPixmap
from PyQt6.QtWidgets import QApplication

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import model, ui, window
from draw import DIM
from ui import CALM, LOG, PHASE, RUN, TOOL, clock, load_prefs, num

PHASES = os.path.join(LOG, "phases.jsonl")


class Tray:
    def __init__(self):
        self.desk = window.Desk(
            "battery-workout",
            "Battery Workout",
            "org.cactus.BatteryWorkout",
            self.make,
            "batteryworkout",
            "battery-workout-app",
        )
        self.look = self.phase = self.stamp = None

    def start(self):
        self.rows = model.lines(PHASES)
        self.gauge = model.Gauge(model.cycles(self.rows))
        for p in model.recent(LOG, 6 * 3600, time.time()):
            self.gauge.feed(p[0], p[2], p[3:-2])
        self.prefer(load_prefs())
        m = self.desk.menu
        m.addAction("Открыть", self.desk.show)
        self.go = m.addAction("…", self.toggle)
        m.addSeparator()
        self.leave = m.addAction("Выход", self.desk.quit)
        self.refresh()
        self.timer = QTimer()
        self.timer.timeout.connect(self.refresh)
        self.timer.start(3000)

    def make(self):
        """The screens for a new window."""
        d = ui.Data()
        d.start()
        return ui.App(d, saved=self.prefer)

    def prefer(self, prefs):
        self.desk.autostart(prefs["autostart"])
        # where there is no tray, somebody still has to send the notifications
        self.desk.stay = bool(prefs["notify"])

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
        self.go.setText("Остановить циклы" if d else "Запустить циклы")
        self.leave.setText("Выход (циклы продолжатся)" if d else "Выход")
        col, level, line = DIM, 0.5, "Циклы остановлены"
        if d:
            name, ramp = PHASE.get(phase, ("…", PHASE["idle"][1]))
            mah = (d.get("part") or {}).get("mah")
            self.gauge.feed(d["t"], d["cur"], d["cells"])
            share = self.gauge.share()
            col = ramp.main
            level = min(self.gauge.v) if share is None else share
            line = f"{name} {clock(time.time() - d['since'])}"
            line += f" · цикл {d['cycle']}" * bool(d["cycle"]) + (f" · {num(mah)} мА·ч" if mah else "")
            line += f" · {d['temp']} °C"
        self.desk.icon.setToolTip(f"Battery Workout\n{line}")
        look = (col, round(level * 10), phase)
        if look != self.look:
            self.look = look
            self.desk.icon.setIcon(picture(col, level, phase))
        self.news(d, phase)

    def toggle(self):
        stop = bool(self.state())
        p = QProcess(self.desk)
        p.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)

        def done(code, how):
            text = bytes(p.readAll()).decode(errors="replace").strip().split("\n")[-1]
            if code or how == QProcess.ExitStatus.CrashExit:
                self.say(
                    f"Не удалось {'остановить' if stop else 'запустить'} циклы",
                    text or "Подробности: battery-workout log",
                )
            p.deleteLater()
            self.refresh()

        p.finished.connect(done)
        p.start("sudo", ["-n", TOOL, "stop" if stop else "start"])
        QTimer.singleShot(1200, self.refresh)

    # ── what is worth a notification ──
    def say(self, title, text, section=1):
        """A click on it opens the window at this section."""
        self.desk.say(title, text, "Открыть", str(section))

    def news(self, d, phase):
        first = self.stamp is None
        old, self.phase = self.phase, phase
        try:
            st = os.stat(PHASES)
            now = (st.st_mtime_ns, st.st_size)
        except OSError:
            now = 0
        fresh = now != self.stamp
        self.stamp = now
        n = len(self.rows)
        if fresh:
            self.rows = model.lines(PHASES)
            self.gauge.learn(model.cycles(self.rows))
        tell = self.say if load_prefs()["notify"] and not first else lambda *a: None
        if phase == "unplugged" and old != "unplugged":
            left = model.reserve(self.rows, model.cycles(self.rows), d, self.gauge)[0]
            tell(
                "Питание отключено",
                ("" if left is None else f"Автономность ≈ {max(1, left):.0f} мин. ")
                + "После подключения питания циклы продолжатся",
            )
        if not fresh:
            return
        for r in self.rows[n:] if n else ():
            if r["phase"] == "stop" and r["why"] not in CALM:
                tell("Циклы остановлены", r["why"][:1].upper() + r["why"][1:])
        key, text, why = model.verdict(model.judge(model.cycles(self.rows)))
        if key != self.desk.remember().get("verdict"):
            if key in ("good", "level", "bad"):
                tell(text, why, 2)  # the charts, where it is explained
            self.desk.remember(verdict=key)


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
        from PyQt6.QtSvg import QSvgRenderer

        im = QImage(256, 256, QImage.Format.Format_ARGB32)
        im.fill(0)
        q = QPainter(im)
        QSvgRenderer(sys.argv[-2]).render(q)
        q.end()
        im.save(sys.argv[-1])
        return
    if not window.screen():
        sys.exit("Окно открывается только в графическом сеансе. Команды для терминала: battery-workout help")
    app = QApplication(sys.argv)  # noqa: F841, it has to stay alive
    tray = Tray()
    if tray.desk.first():
        tray.start()
        tray.desk.run()


if __name__ == "__main__":
    main()
