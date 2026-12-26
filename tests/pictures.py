"""Takes the pictures of the README: the real window without a screen, the worn battery in it is made up.
python3 tests/pictures.py [FOLDER [NAME...]]: without a folder discharge and charts, into docs/."""

import json, math, os, random, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
T = tempfile.TemporaryDirectory()
NOW = time.mktime((2026, 12, 26, 14, 5, 0, 0, 0, 0))
time.time = lambda: NOW  # the same picture whenever it is taken
os.environ.update(
    HOME=T.name,
    XDG_RUNTIME_DIR=T.name,
    BW_RUN=T.name,
    BW_LOG=T.name,
    BW_TOOL="/bin/false",
    DBUS_SESSION_BUS_ADDRESS="unix:path=/nonexistent",
    QT_QPA_PLATFORM="offscreen",
    QT_SCALE_FACTOR="2",
)
sys.path.insert(0, ROOT + "/lib")
sys.dont_write_bytecode = True
from PyQt6.QtWidgets import QApplication
import model, ui, window

SETTINGS = dict(
    discharge_to_mv=3300,
    rest_empty_min=20,
    rest_full_min=20,
    balance_min=0,
    cycles=0,
    temp_max=40,
    siren=0,
    resume=1,
)
# name: what the battery is doing, the tab, what is chosen there
SCENES = dict(
    discharge=("discharge", 0, {}),
    charge=("charge", 0, {}),
    stopped=("idle", 0, {}),
    charts=("discharge", 1, {}),
    curves=("discharge", 1, dict(metric=6)),
    cycles=("discharge", 2, dict(sel=1)),
    settings=("discharge", 3, dict(row=1)),
    journal=("discharge", 4, {}),
)


class Battery:
    """Twelve cycles of three worn cells that are not quite alike, and the records of them. `last` is what it is doing now."""

    HOLDS = 1040, 1240, 1170  # mA·h
    OHM = 0.21, 0.17, 0.22  # at once
    MORE = 0.92, 0.30, 0.72  # ... and within minutes

    def __init__(self, last):
        self.r = random.Random(11)
        self.t, self.n, self.last = 0.0, 0, last
        self.level, self.tired = [0.745, 0.918, 0.690], [0.0] * 3
        self.phases, self.curves, self.samples = [], [], []
        self.note(phase="start")
        self.charge(30, top_up=True)
        self.rest("rest_first", 5)
        for self.n in range(1, 13):
            mah = self.discharge(402 if self.n == 12 and last == "discharge" else None)
            if self.now:
                return
            empty = self.rest("rest_empty", 20)
            self.charge(mah, 980 if self.n == 12 and last == "charge" else None)
            if self.now:
                return
            self.level = [v + self.r.gauss(0, 0.0006) for v in self.level]
            full = self.rest("rest_full", 20)
            self.phases[-1]["gain"] = [b - a for a, b in zip(empty, full)]
        self.n = 0
        self.note(phase="stop", why="остановлено вручную")
        for _ in range(300):
            mv = self.step(4, 0, "idle", 22)
        self.now = dict(phase="idle", since=self.t, cur=0, temp=22, cells=mv, part={})

    now = None  # what the last phase has come to

    def note(self, **what):
        self.phases.append(dict(what, at=self.t, cycle=self.n))

    def step(self, seconds, cur, phase, temp, keep=True):
        """Lets the current flow for a while and measures the cells."""
        self.t += seconds
        self.level = [
            min(0.995, max(0.02, v + cur * seconds / 3600 / h)) for v, h in zip(self.level, self.HOLDS)
        ]
        self.tired = [
            v + (min(0, cur) * r - v) * min(1, seconds / 200) for v, r in zip(self.tired, self.MORE)
        ]
        mv = [
            round(self.at_rest(v) + cur * r + more + self.r.gauss(0, 1.2))
            for v, r, more in zip(self.level, self.OHM, self.tired)
        ]
        if keep:
            self.samples.append(
                (self.t, phase, 0, cur, sum(mv), *mv, temp, 0, 0, 0, "0x0000", 1, self.n, "-")
            )
        return mv

    def at_rest(self, level):
        for (a, low), (b, high) in zip(model.REST_MV, model.REST_MV[1:]):
            if level <= high:
                return a + (b - a) * (level - low) / (high - low)
        return 4200

    def rest(self, phase, minutes):
        for _ in range(minutes * 15):
            mv = self.step(4, 0, phase, 23 if phase == "rest_empty" else 22)
        self.note(phase=phase, seconds=minutes * 60, cells=mv, temp=22)
        return mv

    def discharge(self, until):
        load = 705 if self.n == 4 else self.r.gauss(531, 9)
        start, mah, curve = self.t, 0.0, []
        before = [round(self.at_rest(v) + more) for v, more in zip(self.level, self.tired)]
        mv = before
        while min(mv) > 3300:
            cur = -round(load + self.r.gauss(0, 14))
            mv = self.step(2, cur, "discharge", 23 + min(4, int((self.t - start) / 170)))
            mah -= cur * 2 / 3600
            s = round(self.t - start)
            if not curve or s - curve[-1][0] >= 10:
                curve.append([s, *mv, -cur])
            if s == until:
                self.now = dict(
                    phase="discharge", since=start, cur=cur, temp=26, cells=mv, part=dict(mah=mah)
                )
                return
        self.note(
            phase="discharge",
            seconds=s,
            mah=round(mah, 1),
            wh=round(mah * 0.0112, 3),
            why="слабая ячейка достигла 3300 мВ",
            started=True,
            before=before,
            loaded=mv,
            load_ma=round(load),
            ohm=[round(v * self.r.gauss(1, 0.02), 3) for v in self.OHM],
            end=mv,
            worst=min(mv),
            temp=27,
        )
        self.curves.append(dict(at=self.t, cycle=self.n, curve=curve))
        return mah

    def charge(self, mah, until=None, **more):
        """The current comes in portions, that is how this battery protects itself."""
        start, got, pauses, goal = self.t, 0.0, 0, mah * self.r.gauss(1.02, 0.01)
        while got < goal:
            s = round(self.t - start)
            on = s % 34 < 2.4 + 22 * math.exp(-s / 420)
            cur = round(900 - 200 * got / goal + self.r.gauss(0, 12)) if on else 0
            mv = self.step(2, cur, "charge", 24, s % 4 == 0)
            got += cur * 2 / 3600
            pauses += s % 34 < 2
            if s == until:
                self.now = dict(phase="charge", since=start, cur=cur, temp=24, cells=mv, part=dict(mah=got))
                return
        self.note(
            phase="charge",
            seconds=round(self.t - start),
            mah=round(got, 1),
            why="ток заряда прекратился",
            started=True,
            stop=False,
            top=4258,
            pauses=pauses,
            cells=mv,
            temp=24,
            **more,
        )

    def save(self, folder):
        """The files of the engine; the last measurement was made NOW. Returns what the engine would tell the window."""
        os.mkdir(folder)
        late = NOW - self.t
        day = lambda v: dict(v, at=time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(v["at"] + late)))
        for name, rows in ("phases", self.phases), ("curves", self.curves):
            with open(f"{folder}/{name}.jsonl", "w") as f:
                f.writelines(json.dumps(day(v)) + "\n" for v in rows)
        with open(folder + "/samples.csv", "w") as f:
            f.write("t\n")
            f.writelines(",".join(map(str, (round(v[0] + late, 1), *v[1:]))) + "\n" for v in self.samples)
        now = dict(self.now, t=NOW, since=self.now["since"] + late, cycle=self.n, volt=sum(self.now["cells"]))
        return dict(
            now, part=dict(now["part"], phase=now["phase"]), planned=None, ac=1, state=0, remain=0, full=0
        )


def main():
    folder = sys.argv[1] if len(sys.argv) > 1 else ROOT + "/docs"
    names = sys.argv[2:] or (SCENES if len(sys.argv) > 1 else ("discharge", "charts"))
    qt = QApplication([])
    known = {}
    for name in names:
        kind, tab, chosen = SCENES[name]
        ui.LOG = f"{T.name}/{kind}"
        if kind not in known:
            live = Battery(kind).save(ui.LOG)
            d = known[kind] = ui.Data()
            d.records()
            d.history()
            d.live, d.active, d.settings = live, kind != "idle", SETTINGS
        app = ui.App(known[kind], splash=False)
        app.tab = app.before = tab
        desk = window.Desk("battery-workout", "Battery Workout", "org.test.Pictures", lambda: app, "", "")
        w = window.Window(desk, app)
        w.resize(135 * 9 + 16, 38 * 19 + 16)
        w.show()
        vars(app).update(chosen)
        app.t0 = app.tab_at = app.chart_at = 0  # nothing is on its way any more
        app.key_ = None
        qt.processEvents()
        w.frame()
        print(name, w.grab().save(f"{folder}/{name}.png"), app.wrong or "")
        w.hide()
    sys.stdout.flush()
    T.cleanup()
    os._exit(0)  # Qt and Python would tidy up in an order that ends in a crash


if __name__ == "__main__":
    main()
