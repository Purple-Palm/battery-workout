"""Runs the workout logic against an imitated battery; nothing here touches the real one."""

import glob, importlib.machinery, importlib.util, json, os, sys, tempfile, threading, time
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True
# whatever goes wrong here, the folders of the real program are out of reach
os.environ.update({"BW_" + k: f"{tempfile.gettempdir()}/bw-none/{k}" for k in ("LOG", "RUN", "CONF", "WANT")})
l = importlib.machinery.SourceFileLoader("bw", ROOT + "/bin/battery-workout")
s = importlib.util.spec_from_loader("bw", l)
bw = importlib.util.module_from_spec(s)
l.exec_module(bw)


class PowerOff(BaseException):
    pass  # the laptop dies: nothing is cleaned up


class Fake:
    def __init__(
        self,
        cap=(600, 600, 600),
        soc=(0.8, 0.95, 0.7),
        ohm=0.15,
        accepts=True,
        heat=0,
        fallback=False,
        die=False,
        load=700,
        leak=False,
        lost=None,
        back=None,
        glitch=0,
        stop_at=None,
        trickle=0,
        off_at=None,
        slip=None,
        deaf=0,
    ):
        self.t = 1e9
        self.cap = list(cap)
        self.soc = list(soc)
        self.ohm = ohm
        self.accepts = accepts
        self.m = "auto"
        self.modes = []
        self.temp = 24.0
        self.heat = heat
        self.fallback = fallback
        self.load = load
        self.ac = 1
        self.die = die
        self.full = False
        self.leak = leak
        self.lost = lost
        self.glitch = glitch
        self.reads = 0
        self.stop_at = stop_at
        self.trickle = trickle
        self.back = back
        self.off_at = off_at
        self.slip = slip
        self.deaf = deaf

    def cur(self):
        if not self.ac:
            return -self.load  # no charger: the laptop lives on the battery
        if self.m == "discharge" and not (self.fallback and min(self.soc) < 0.5):
            return -self.load
        if self.m == "auto" and self.accepts and not self.full:
            # constant current, then constant voltage
            i = min(900, (12600 - sum(map(self.ocv, self.soc))) / 3 / self.ohm)
            if i > 60:
                return round(i)
            if self.trickle:
                return self.trickle  # never says that it has had enough
            self.full = True
        return 0

    def sleep(self, d):
        c = self.cur()
        before = self.t
        self.t += d
        if self.stop_at and self.t > 1e9 + self.stop_at:
            self.stop_at = None
            raise SystemExit  # the user stops it
        if self.slip and self.t > 1e9 + self.slip and self.m == "discharge":
            self.m = "auto"
            self.slip = None  # the controller forgets the order
        if self.lost:
            self.ac = int(not 1e9 + self.lost < self.t < 1e9 + (self.back or 1e9))
        if self.off_at and self.t > 1e9 + self.off_at:
            self.disk = open(bw.WANT).read()
            raise PowerOff  # Python still unwinds, a real laptop does not: remember the disk as it was
        if self.leak and c > 0:
            c = 0  # the charge goes nowhere
        for i in range(3):
            self.soc[i] = max(0, min(1, self.soc[i] + c * d / 3600 / self.cap[i]))
        if self.m == "discharge":
            self.full = False
        self.temp += self.heat * d / 60 if c else -min(0.02 * d, max(0, self.temp - 24)) if self.heat else 0
        self.refresh(before)

    def now(self):
        return self.t

    def alarm(self):
        self.alarms = getattr(self, "alarms", 0) + 1

    def ocv(self, x):
        return 3000 + 1200 * x**0.5 if x > 0 else 2900

    def read(self):
        x = self.true()
        self.shown = getattr(self, "shown", None) or x
        self.reads += 1
        if self.deaf and self.reads % self.deaf == 0:
            raise OSError(62, "Timer expired")  # now and then the controller does not answer in time
        bad = self.glitch and self.reads % self.glitch == 0  # now and then one number is caught half-updated
        return dict(
            self.shown,
            t=self.t,
            ac=x["ac"],
            state=x["state"],
            **({"cells": [self.shown["cells"][0], 4400, self.shown["cells"][2]]} if bad else {}),
        )

    def refresh(self, before):
        """Like the real controller: each number is renewed every 4 seconds, but not at the same moment."""
        x = self.true()
        self.shown = getattr(self, "shown", None) or x
        for i, name in enumerate(("cur", "volt", "cells", "temp")):
            if (self.t - i) // 4 != (before - i) // 4:
                self.shown = dict(self.shown, **{name: x[name]})

    def true(self):
        c = self.cur()
        cells = [round(self.ocv(x) + c * self.ohm) for x in self.soc]
        return dict(
            t=self.t,
            ac=0 if self.m == "discharge" else self.ac,
            state=1 if c < 0 else 2 if c > 0 else 0,
            remain=100,
            volt=sum(cells),
            full=0,
            cur=c,
            temp=round(self.temp),
            want_ma=0,
            want_mv=12600,
            flags=0,
            cycles=73,
            cells=cells,
        )

    def mode(self, m):
        assert m in bw.MODES
        self.m = m
        self.modes.append(m)


sys.stdout.reconfigure(line_buffering=True)
real = print
bw.print = lambda *a, **k: None


def go(
    name, want, cycles=3, full=None, part=None, reported=False, run={}, conf=None, away=0, levelled=None, **k
):
    f = Fake(**k)
    d = tempfile.mkdtemp()
    bw.CONF = d + "/conf.json"
    conf and open(bw.CONF, "w").write(json.dumps(conf))
    w = bw.Workout(f, d)
    w.state = d + "/state.json"
    try:
        w.run(cycles, **run)
    except SystemExit:
        w.stopped("остановлено вручную")
    except bw.Stop as e:
        w.stopped(str(e))
        isinstance(e, bw.Danger) and w.cool_down()
    finally:
        w.set("auto")
    rows = [json.loads(l) for l in open(d + "/phases.jsonl")]
    csv = [l.rstrip("\n").split(",") for l in open(d + "/samples.csv")]
    text = open(d + "/log.txt").read().splitlines()
    why = rows[-1]["why"]
    n = sum(r["phase"] == "discharge" and not r.get("interrupted") for r in rows)
    charges = {r["why"] for r in rows if r["phase"] == "charge" and "why" in r}
    low = min(min(map(int, x[5:8])) for x in csv[1:])
    cut = [r["phase"] for r in rows if r.get("interrupted")]
    checks = dict(
        reason=want in why + " ".join(charges),
        mode=f.m == "auto",
        low=low > 2700,
        alarm=bool(getattr(f, "alarms", 0)) == ("siren" in name),
        header=",".join(csv[0]) == bw.COLUMNS,
        columns=all(len(x) == len(csv[0]) for x in csv),
        last_line=text[-1].endswith("Остановка: " + why),
        full=full is None or n >= full,
        state=json.load(open(w.state))["cells"] is not None,
        numbers=[r["cycle"] for r in rows if r["phase"] == "discharge" and not r.get("interrupted")]
        == list(range(run.get("first", 1), run.get("first", 1) + n)),
        top_up=cut == ["charge"]
        or bool(run.get("top_up") or away) == any(r.get("top_up") for r in rows)
        or "for good" in name,
        low_set=not conf or "discharge_to_mv" not in conf or low > conf["discharge_to_mv"] - 400,
        away=sum(r["phase"] == "unplugged" and not r.get("interrupted") for r in rows) == away,
        curves=[
            json.loads(l)["cycle"]
            for l in (open(d + "/curves.jsonl") if os.path.exists(d + "/curves.jsonl") else ())
        ]
        == [
            r["cycle"]
            for r in rows
            if r["phase"] == "discharge" and not r.get("interrupted") and r["started"]
        ],
        levelled=levelled is None
        or sum(r["phase"] == "balance" and not r.get("interrupted") for r in rows) == levelled,
        plugged=sum(r["phase"] == "plugged" for r in rows)
        == (
            away
            if "comes back" in name or "levelling" in name
            else sum(r["phase"] == "plugged" for r in rows)
        ),
        part=part is None or cut == [part],
        slips=k.get("slip") is None
        or [r.get("slips", 0) for r in rows if r["phase"] == "discharge"] == [1, 0, 0]
        and all(r["why"].startswith("слабая") for r in rows if r["phase"] == "discharge"),
    )
    if reported:
        out = []
        bw.print = lambda *a, **k: out.append(" ".join(map(str, a)))
        bw.report(d + "/phases.jsonl")
        bw.print = lambda *a, **k: None
        checks["report"] = sum("отдала" in o for o in out) >= n and "Остановка" in out[-1]
        if "show" in sys.argv:
            real("\n".join(out))
            real("\n".join(text[:9]))
    bad = [c for c, v in checks.items() if not v]
    real(
        "PASS" if not bad else f"FAIL {bad}",
        name,
        "|",
        why,
        "|",
        "; ".join(sorted(charges)),
        "| discharges",
        n,
        "| lowest cell",
        low,
        "| cut",
        cut,
    )
    return not bad


tests = [
    lambda: go("three cycles", "все циклы пройдены", full=3, reported=True),
    lambda: go(
        "endless until the user stops it",
        "остановлено вручную",
        cycles=None,
        full=6,
        stop_at=100000,
        cap=(200, 260, 180),
    ),
    lambda: go(
        "stopped in the middle of a discharge",
        "остановлено вручную",
        cycles=None,
        part="discharge",
        stop_at=900,
        reported=True,
    ),
    lambda: go(
        "stopped in the middle of a charge", "остановлено вручную", cycles=None, part="charge", stop_at=4600
    ),
    lambda: go("endless trickle at the end of a charge", "почти ничего", trickle=35, full=3),
    lambda: go("refuses charge", "не приняла заряд", accepts=False),
    lambda: go("overheats", "нагрелась", heat=3),
    lambda: go("overheats, the siren is allowed", "нагрелась", heat=3, conf=dict(siren=1)),
    lambda: go("controller falls back to mains", "все циклы", fallback=True),
    lambda: go("controller slips back once and is asked again", "все циклы", full=3, slip=900),
    lambda: go("very weak cells", "все циклы", cap=(60, 60, 60)),
    lambda: go("too much spread", "", soc=(0.9, 0.95, 0.1), cap=(600, 600, 4000)),
    lambda: go("huge resistance", "", ohm=1.2),
    lambda: go("half-updated numbers", "все циклы", glitch=97),
    lambda: go("a controller that does not always answer", "все циклы", full=3, deaf=7),
    lambda: go(
        "charger gone while resting, comes back",
        "все циклы",
        full=3,
        lost=3000,
        back=4000,
        away=1,
        reported=True,
    ),
    lambda: go(
        "charger gone for good, the user stops it",
        "остановлено вручную",
        full=1,
        lost=3000,
        stop_at=9000,
        away=1,
        cycles=None,
        part=None,
    ),
    lambda: go(
        "charger gone during a discharge, comes back", "все циклы", full=3, lost=900, back=5000, away=1
    ),
    lambda: go("charger gone during a charge, comes back", "все циклы", full=3, lost=4600, back=5000, away=1),
    lambda: go("charger comes and goes", "все циклы", full=3, lost=4600, back=4606),
    lambda: go("charge leaks away", "намного больше", leak=True, soc=(0.6, 0.7, 0.5)),
]
tests += [
    lambda: go(
        "continue after a pause, half empty",
        "все циклы",
        full=3,
        reported=True,
        run=dict(top_up=True, first=8),
        soc=(0.3, 0.5, 0.2),
    ),
    lambda: go(
        "continue, already full",
        "все циклы",
        full=2,
        cycles=2,
        run=dict(top_up=True, first=4),
        soc=(1, 1, 1),
        ohm=0.3,
    ),
    lambda: go(
        "settings: 2 cycles, short rests",
        "все циклы",
        cycles=None,
        full=2,
        conf=dict(cycles=2, rest_empty_min=5, rest_full_min=1, discharge_to_mv=3500, siren="x"),
    ),
    lambda: go(
        "charger gone while topping up, comes back",
        "все циклы",
        full=3,
        run=dict(top_up=True),
        soc=(0.3, 0.5, 0.2),
        lost=100,
        back=2000,
        away=1,
    ),
    lambda: go("levelling after every charge", "все циклы", full=3, conf=dict(balance_min=60), levelled=3),
    lambda: go(
        "charger gone while levelling",
        "все циклы",
        full=3,
        conf=dict(balance_min=600),
        lost=9000,
        back=9900,
        away=1,
    ),
]


def unplugged():
    f = Fake()
    f.ac = 0
    w = bw.Workout(f, tempfile.mkdtemp())
    d = w.discharge()
    ok = d["why"] == "зарядка отключена" and f.m == "auto"
    real("PASS" if ok else "FAIL", "charger unplugged |", d["why"])
    return ok


class Boom(Fake):
    def read(self):
        if self.m == "discharge" and self.t > 1e9 + 30:
            raise OSError("EC")
        return super().read()


def crash():
    f = Boom()
    w = bw.Workout(f, tempfile.mkdtemp())
    try:
        w.discharge()
    except OSError:
        pass
    ok = f.m == "auto"
    real("PASS" if ok else "FAIL", "crash while discharging | mode", f.m)
    return ok


def boots():
    """What happens at the next boot after different endings."""
    ok = []
    for name, off, lost, resume, again, says in (
        ("died without the charger", 4500, 3000, 1, True, "проработал без зарядки 2"),
        (
            "died without the charger, then waited for the user",
            4500,
            3000,
            0,
            False,
            "проработал без зарядки 2",
        ),
        ("died in the middle of a discharge", 700, None, 1, False, "посреди разряда"),
        ("died at rest", 2500, None, 1, True, "Запуск"),
        ("switched off in the settings", 2500, None, 0, False, "перезагрузили"),
        ("rebooted", None, None, 1, True, "выключают или перезагружают"),
        ("stopped by the user, then rebooted", None, None, 1, False, "остановлено вручную"),
    ):
        d = tempfile.mkdtemp()
        bw.WANT = d + "/wanted"
        bw.LOG = d
        bw.CONF = d + "/conf.json"
        open(bw.CONF, "w").write(json.dumps(dict(resume=resume)))
        bw.boot_id = lambda: "one"
        bw.put(bw.WANT, json.dumps(dict(boot="one", discharging=False)))
        f = Fake(off_at=off, lost=lost, stop_at=None if off else 2500)
        w = bw.Workout(f, d, want=bw.WANT)
        if not bw.wanted():
            ok.append(name + ": the first start was refused")
        try:
            w.run()
        except PowerOff:
            open(bw.WANT, "w").write(f.disk)
        except SystemExit:
            if "user" in name:
                os.remove(bw.WANT)
            w.stopped(bw.RESTART if os.path.exists(bw.WANT) else "остановлено вручную")
        bw.boot_id = lambda: "two"
        got = bw.wanted()
        if got != again:
            ok.append(f"{name}: start at boot is {got}")
        if os.path.exists(bw.WANT) != again:
            ok.append(name + ": the mark is wrong")
        if "waited" in name:  # the window was open for a while, then the user has started the cycles again
            with bw.open_samples(d + "/samples.csv") as s:
                s.writelines(bw.row(dict(Fake().read(), want_ma=0), "idle", 0, "") for _ in range(500))
            bw.put(bw.WANT, json.dumps(dict(boot="two", discharging=False)))
        if got or "waited" in name:
            f2 = Fake(stop_at=1000)
            f2.t = f.t + 600
            f2.stop_at = f2.t - 1e9 + 500
            w = bw.Workout(f2, d, want=bw.WANT)
            try:
                w.run()
            except SystemExit:
                w.stopped("остановлено вручную")
        text = open(d + "/log.txt").read()
        if says not in text:
            ok.append(f'{name}: no "{says}" in the log')
        if ("died without" in name) != ('"died"' in open(d + "/phases.jsonl").read()):
            ok.append(name + ": wrong record about the end")
    real("FAIL" if ok else "PASS", "next boot after seven endings", ok)
    return not ok


def packing():
    d = tempfile.mkdtemp()
    w = bw.Workout(Fake(), d)
    w.sample("x")
    bw.tidy(w, 10)
    w.sample("y")
    w.samples.close()
    for _ in range(50):
        if glob.glob(d + "/*.gz"):
            break
        time.sleep(0.1)
    ok = len(glob.glob(d + "/samples-until-*.gz")) == 1 and open(d + "/samples.csv").read().count("\n") == 2
    real("PASS" if ok else "FAIL", "a big samples.csv is packed and begun anew")
    return ok


class Trap:
    """Stands for a module; what could reach the real laptop is written down instead of being done."""

    def __init__(self, real, **own):
        self.__dict__.update(own, real=real)

    def __getattr__(self, name):
        return getattr(self.real, name)


def strangers():
    """On a laptop nobody has checked nothing is read, sent, started or recorded, whatever is asked."""
    d = tempfile.mkdtemp()
    keep = {
        k: getattr(bw, k)
        for k in ("EC", "CALL", "LOG", "RUN", "WANT", "CONF", "dmi", "subprocess", "os", "sys")
    }
    done = []
    trap = lambda name: lambda *a, **k: done.append(name)
    bw.os = Trap(os, geteuid=lambda: 0, execvp=trap("sudo"), execv=trap("exec"), fork=trap("fork"))
    bw.subprocess = Trap(keep["subprocess"], run=trap("run"), Popen=trap("popen"))
    for k in ("EC", "CALL", "LOG", "RUN", "WANT", "CONF"):
        setattr(bw, k, f"{d}/{k}")
    open(bw.CALL, "w").close()
    bw.dmi = dict(sys_vendor="HP", product_name="HP Pavilion", board_name="1234").get
    said = []
    mute, bw.print = bw.print, lambda *a, **k: said.append(a[0])
    codes = {}
    for cmd in ("check", "auto", "wanted", "start", "status", "watch", "probe", "run"):
        bw.sys = Trap(sys, argv=["battery-workout", cmd])
        try:
            bw.main()
            codes[cmd] = "went on"
        except SystemExit as e:
            codes[cmd] = int(e.code or 0)
    try:
        bw.Laptop()
        codes["object"] = "exists"
    except SystemExit:
        codes["object"] = 1
    left = sorted(os.listdir(d))
    bw.dmi = dict(sys_vendor="HP", product_name="HP Laptop 15-bw0xx", board_name="8332").get
    known = bw.stranger() is None and bool(bw.Laptop())
    bw.print = mute
    for k, v in keep.items():
        setattr(bw, k, v)
    want = dict(check=1, auto=0, wanted=1, start=1, status=1, watch=1, probe=1, run=1, object=1)
    ok = (
        codes == want
        and left == ["CALL"]
        and not done
        and known
        and sum("не поддерживается" in v for v in said) == 8
    )
    real("PASS" if ok else f"FAIL {codes} {left} {done} {known}", "an unknown laptop is left alone")
    return ok and not os.path.getsize(d + "/CALL")


def command(d, *argv, **own):
    """One command of the real program, with folder `d` in place of the system. Returns what it has said."""
    said = []
    paths = dict(EC="ec/io", CALL="acpi/call", LOG="log", RUN="run", CONF="conf.json", WANT="lib/wanted")
    with mock.patch.multiple(
        bw,
        **{k: f"{d}/{v}" for k, v in paths.items()},
        **dict(
            dict(
                dmi=dict(sys_vendor="HP", board_name="8332").get,
                active=lambda: False,
                os=Trap(os, geteuid=lambda: 0),
                sys=Trap(sys, argv=["battery-workout", *argv]),
                time=Trap(time, sleep=lambda s: None),
                subprocess=Trap(
                    bw.subprocess, run=mock.Mock(return_value=mock.Mock(returncode=0)), Popen=mock.Mock()
                ),
                print=lambda *a, **k: said.append(" ".join(map(str, a))),
            ),
            **own,
        ),
    ):
        try:
            bw.main()
        except SystemExit as e:
            said.append(str(e.code))
        except bw.NoModule as e:
            said.append(str(e))
    return "\n".join(said)


def first_launch():
    """The window is opened and the log is asked for before there was any cycle, so before there is a folder for it."""
    d = tempfile.mkdtemp()
    asked = iter([False, True])
    t = command(d, "watch", Laptop=Fake, active=lambda: next(asked))
    ok = t.count('"cells"') == 5 and os.path.exists(d + "/log/samples.csv")
    os.remove(d + "/log/samples.csv")
    ok = ok and command(d, "log") == command(d, "report") == "Записей ещё нет"
    real("PASS" if ok else "FAIL", "the first launch, nothing is recorded yet")
    return ok


def no_module():
    """After an update of the kernel its modules may be missing: every command says so, and start starts nothing."""
    d = tempfile.mkdtemp()
    os.makedirs(d + "/log")
    ok = []
    run = mock.Mock(return_value=mock.Mock(returncode=0))
    for cmd in ("status", "watch", "start"):
        ok.append("ec_sys" in command(d, cmd, subprocess=Trap(bw.subprocess, run=run)))
    os.mkdir(d + "/ec")
    open(d + "/ec/io", "wb").write(bytes(256))
    for cmd in ("auto", "start"):
        ok.append("acpi_call" in command(d, cmd, subprocess=Trap(bw.subprocess, run=run)))
    ok += [not run.called, not os.path.exists(d + "/lib/wanted")]
    ok.append("acpi_call" in command(d, "run") and "модуль ядра acpi_call" in open(d + "/log/log.txt").read())
    real("PASS" if all(ok) else f"FAIL {ok}", "a missing kernel module is named")
    return all(ok)


def counted():
    """The number of cycles in the settings counts from the start by the user, whatever happens to the laptop since."""
    d = tempfile.mkdtemp()
    open(d + "/conf.json", "w").write(json.dumps(dict(cycles=3)))
    [os.mkdir(f"{d}/{v}") or open(f"{d}/{v}/{f}", "w").close() for v, f in (("ec", "io"), ("acpi", "call"))]
    p = d + "/log/phases.jsonl"
    done = lambda: [
        r["cycle"] for r in bw.records(p) if r["phase"] == "discharge" and not r.get("interrupted")
    ]
    seen = []
    for boot, stop_at in (("one", 9000), ("two", None)):
        own = dict(boot_id=lambda: boot, Laptop=lambda: Fake(stop_at=stop_at))
        command(d, "start" if boot == "one" else "wanted", **own)
        command(d, "run", **own)
        seen.append(done())
    ok = 0 < len(seen[0]) < 3 and seen[1] == [1, 2, 3] and not os.path.exists(d + "/lib/wanted")
    for lost, want in ((False, [1, 2, 3, 4, 5, 6]), (True, [1, 2, 3])):
        command(d, "start", boot_id=lambda: "two")
        lost and os.remove(p)
        command(d, "run", boot_id=lambda: "two", Laptop=Fake)
        seen.append(done())
        ok = ok and seen[-1] == want
    real(
        "PASS" if ok else "FAIL",
        "three cycles are three, with a reboot in between or without the old log",
        seen,
    )
    return ok


def cut_off():
    """The power goes in the middle of a line, here even in the middle of a letter. The log stays usable, what is written
    next is not lost, and no number is given twice."""
    d = tempfile.mkdtemp()
    p = d + "/log/phases.jsonl"
    command(d, "run", "2", Laptop=Fake)
    text = open(p, "rb").read()
    open(p, "wb").write(text[: text.rindex("пройдены".encode()) + 3])
    s = d + "/log/samples.csv"
    open(s, "a").write("1000000000.0,rest_fu")
    open(d + "/log/log.txt", "ab").write("Остановка".encode()[:-1])
    command(d, "run", "1", Laptop=Fake)
    rows = list(bw.records(p))
    ok = [r["cycle"] for r in rows if r["phase"] == "discharge"] == [1, 2, 3]
    ok = ok and [r["phase"] for r in rows].count("start") == 2 and rows[-1]["phase"] == "stop"
    ok = ok and {l.count(",") for l in open(s)} == {bw.COLUMNS.count(","), 1}
    ok = ok and command(d, "report").count("отдала") == 3 and command(d, "log").count("отдала") == 3
    lines = open(p, errors="replace").readlines()
    lost = next(i for i, l in enumerate(lines) if '"discharge"' in l)
    open(p, "w").writelines(lines[:lost] + lines[lost + 1 :])
    ok = ok and bw.next_cycle(p) == 4
    real("PASS" if ok else "FAIL", "a record cut by a power loss")
    return ok


class Dead(Fake):
    """A controller that never answers, and takes its time to say so."""

    def read(self):
        self.t += 2.5
        raise OSError(62, "Timer expired")


def details():
    d = tempfile.mkdtemp()
    ok = []
    gate = threading.Event()
    with mock.patch.object(os, "sync", gate.wait):
        a = time.time()
        bw.flush(0.2)
        ok.append(time.time() - a < 5)  # a disk that is busy for minutes does not keep the watchdog waiting
    gate.set()
    with mock.patch.object(bw, "glob", Trap(glob, glob=lambda p: [d + "/gone"])):
        ok.append(object.__new__(bw.Laptop).context().count(",") == 2)  # a sensor that has just gone
    f = Dead()
    ok.append(
        not bw.Workout(f, d + "/dead").mains() and f.t < 1e9 + 15
    )  # the watchdog would wait 45 s, not more
    ok.append("от 3200 до 3700" in command(d, "set", "discharge_to_mv=3100"))
    ok.append("siren" in command(d, "set", "speed=1") and not os.path.exists(d + "/conf.json"))
    command(d, "set", "cycles=5", "siren=1")
    ok.append(json.load(open(d + "/conf.json"))["cycles"] == 5)
    r = dict(phase="discharge", seconds=60, mah=9, wh=1, why="", before=[1] * 3, end=[1] * 3, temp=20)
    ok += [bw.describe(dict(r, slips=n)).endswith(t) for n, t in ((1, " 1 раз"), (2, " 2 раза"))]
    real("PASS" if all(ok) else f"FAIL {ok}", "a slow disk, a lost sensor, wrong settings, the words")
    return all(ok)


tests += [unplugged, crash, boots, packing, strangers]
tests += [first_launch, no_module, counted, cut_off, details]
part = next((a for a in sys.argv[1:] if "/" in a), "0/1")
i, n = map(int, part.split("/"))  # 0/4, 1/4 ...: a share of the tests, to run several at once


def timed(t):
    a = time.time()
    ok = t()
    "time" in sys.argv and real(f"      {time.time() - a:.1f} s")
    return ok


sys.exit(not all([timed(t) for t in tests[i::n]]))
