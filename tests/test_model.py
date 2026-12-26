"""The verdict on made-up batteries: it must see a real change and must not see one in noise."""

import contextlib, io, json, os, random, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT + "/lib")
sys.dont_write_bytecode = True
import model


def made(
    n,
    mah=lambda i: 95,
    ohm=lambda i: 0.2,
    spread=lambda i: 220,
    load=lambda i: 530,
    temp=lambda i: 22,
    noise=0.05,
    seed=1,
):
    r = random.Random(seed)
    rows = [dict(at="2026-12-26 00:00:00", cycle=0, phase="start")]
    q = lambda v, k=1: v * (1 + r.gauss(0, noise * k))
    for i in range(n):
        m = q(mah(i))
        l = q(load(i), 0.3)
        s = spread(i) + r.gauss(0, 1)
        at = f"2027-01-{1 + i // 16:02d} {i % 16:02d}:00:00"
        rows += [
            dict(
                at=at,
                cycle=i + 1,
                phase="rest_first" if not i else "rest_full",
                seconds=1200,
                cells=[0, 0, 0],
                gain=[1, 1, 1],
            ),
            dict(
                at=at,
                cycle=i + 1,
                phase="discharge",
                seconds=round(m / l * 3600),
                mah=m,
                wh=m * 0.011,
                why="-",
                started=True,
                before=[3940, 4100, round(4100 - s)],
                ohm=[q(ohm(i), 0.5)] * 3,
                end=[3295, 3800, 3400],
                temp=temp(i),
            ),
            dict(at=at, cycle=i + 1, phase="rest_empty", seconds=1200, cells=[3855, 4046, 3806]),
            dict(at=at, cycle=i + 1, phase="charge", seconds=2400, mah=m, top=4260, pauses=70, why="-"),
        ]
    return rows


bad = 0


def check(name, want, rows):
    global bad
    cs = model.cycles(rows)
    s = model.judge(cs)
    v = model.verdict(s)
    ok = v[0] in want.split("|")
    bad += not ok
    print("PASS" if ok else "FAIL", name, "|", v[0], "|", v[1], "|", v[2])
    return cs, rows


check("nothing yet", "few", made(0))
check("three cycles", "few", made(3))
check("steady", "flat", made(30))
check("capacity grows", "good", made(20, mah=lambda i: 90 + 2 * i))
check("capacity falls", "bad", made(20, mah=lambda i: 120 - 2 * i))
check("resistance falls", "good", made(20, ohm=lambda i: 0.22 - 0.003 * i))
check("only the cells come together", "level", made(20, spread=lambda i: 226 - 1.5 * i))
check("they argue", "mixed", made(30, mah=lambda i: 90 + 2 * i, ohm=lambda i: 0.2 + 0.004 * i))
check(
    "a heavy load by day is not a decline",
    "flat",
    made(40, mah=lambda i: 95 if i % 16 < 10 else 50, load=lambda i: 530 if i % 16 < 10 else 850),
)
check(
    "a warmer room is not a cure",
    "flat|few",
    made(16, mah=lambda i: 90 if i < 9 else 120, temp=lambda i: 21 if i < 9 else 30),
)
check(
    "growth is seen through the noise of the days",
    "good",
    made(
        60, mah=lambda i: (90 + i) * (1 if i % 16 < 10 else 0.5), load=lambda i: 530 if i % 16 < 10 else 850
    ),
)
check("900 cycles, quickly", "good", made(900, mah=lambda i: 90 + 0.05 * i))
wrong = sum(
    model.verdict(model.judge(model.cycles(made(24, seed=k))))[0] in ("good", "bad") for k in range(100)
)
ok = wrong <= 12
bad += not ok
print("PASS" if ok else "FAIL", f"false alarms on a battery that does not change: {wrong} of 100")


def play(steps, start=(0.75, 0.92, 0.69), per=(1040, 1240, 1170), noise=1, seed=3):
    """A worn battery second by second: under load the cells sag more and more, afterwards they recover for minutes.
    steps: (minutes, mA). Yields t, mA as reported, mV of the cells, true charge."""
    r = random.Random(seed)
    v = list(start)
    deep = [0.0] * 3
    t = 1000.0
    shown = 0

    def rest(q):
        return next(
            a + (b - a) * (q - p) / (w - p)
            for (a, p), (b, w) in zip(model.REST_MV, model.REST_MV[1:])
            if q <= w
        )

    for minutes, cur in steps:
        for k in range(int(minutes * 30)):
            t += 2
            now = cur if cur <= 0 else cur * (k % 30 < 20)
            v = [a + now * 2 / 3600 / p for a, p in zip(v, per)]
            deep = [a + (now * o - a) * 2 / 200 for a, o in zip(deep, (1.0, 0.3, 0.7))]
            yield t, shown, [round(rest(a) + now * 0.2 + d + r.gauss(0, noise)) for a, d in zip(v, deep)], v
            shown = now  # the current is reported one reading late, as the controller does


def follow(g, run):
    return [(t, cur, g.feed(t, cur, mv), true) for t, cur, mv, true in run]


def off(x):
    return max(abs(a - b) for a, b in zip(x[2], x[3])) * 100


def say(name, ok, more=""):
    global bad
    bad += not ok
    print("PASS" if ok else "FAIL", name, more)


hist = made(6)
[r.update(cells=[3856, 4041, 3812]) for r in hist if r["phase"] == "rest_empty"]
g = model.Gauge(model.cycles(hist))
g.give, g.take = [1144, 1116, 1287], [936, 1364, 1053]  # what it has learned is 10 % off
x = follow(g, play([(5, 0), (10, -530), (20, 0), (12, 600), (20, 0)]))
say(
    "the level of a cell follows its real charge through a whole cycle",
    max(map(off, x)) < 2,
    f"worst {max(map(off, x)):.1f} points",
)
step = max(abs(a - b) for p, q in zip(x, x[1:]) for a, b in zip(p[2], q[2])) * 100
say("… without a jump when the load comes and goes", step < 0.6, f"{step:.2f}")
r = [p[2][0] for p in x[int(15 * 30) + 2 : int(35 * 30)]]
say(
    "… and does not rise while the battery only recovers",
    (max(r) - min(r)) * 100 < 1.5,
    f"{(max(r) - min(r)) * 100:.1f}",
)
w = (
    max(
        max(abs(model.full(m) - b) for m, b in zip(mv, true)) for _, _, mv, true in play([(5, 0), (10, -530)])
    )
    * 100
)
say("… where the voltage alone would be far off", w > 30, f"{w:.0f} points")
g.v = None
x = follow(g, list(play([(10, -530), (25, 0)]))[200:])
say(
    "started in the middle of a discharge it is right again after the rest",
    off(x[-1]) < 2,
    f"{off(x[0]):.0f} -> {off(x[-1]):.1f} points",
)
g.feed(x[-1][0] + 9000, 0, [3700, 3700, 3700])
say("after hours without readings it starts from the voltage", abs(g.v[0] - model.full(3700)) < 0.001)
g = model.Gauge()
g.feed(0, 0, [3900] * 4)
say(
    "a new battery with four cells and no history",
    len(g.feed(5, -500, [3850] * 4)) == 4 and g.left() is None and g.share() is None,
)
say(
    "the scale only rises",
    all(model.full(m) <= model.full(m + 10) for m in range(2900, 4300, 10))
    and model.full(2900) == 0
    and model.full(4300) == 1,
)
cs, rows = model.cycles(made(10)), made(10)
L = dict(cells=[3940, 4100, 3880], cur=0, cycle=11, part=None)
r = {
    p: model.reserve(rows, cs, dict(L, phase=p, part=dict(mah=m)))[0]
    for p, m in (("discharge", 0), ("rest_empty", 0), ("charge", 50), ("rest_full", 0), ("idle", 0))
}
ok = (
    r["rest_full"] == r["discharge"] > r["charge"] > r["rest_empty"] == model.TAIL and r["idle"] > r["charge"]
)
bad += not ok
print("PASS" if ok else "FAIL", "minutes without the charger", {k: round(v, 1) for k, v in r.items()})
ok = model.reserve([], [], dict(L, phase="idle")) == (None, None)
bad += not ok
print("PASS" if ok else "FAIL", "no data, no estimate")
log = [r for r in made(3) if r["phase"] == "discharge"]
number = lambda *n: [c["n"] for c in model.cycles([dict(r, cycle=i) for r, i in zip(log, n)])]
say(
    "a cycle has the number the log gives it, and no number comes twice",
    (number(1, 2, 3), number(0, 1, 2), number(4, 4, 5)) == ([1, 2, 3], [0, 1, 2], [4, 5, 6]),
)
with tempfile.TemporaryDirectory() as d:
    with open(d + "/phases.jsonl", "wb") as f:
        f.write(
            b"\n".join(
                [json.dumps(log[0]).encode(), '{"why": "больше'.encode()[:-1], json.dumps(log[1]).encode()]
            )
        )
    say("a line cut in the middle of a letter costs only itself", len(model.lines(d + "/phases.jsonl")) == 2)
    sys.argv = ["model.py", d + "/none"]
    with contextlib.redirect_stdout(io.StringIO()) as out:
        model.main()
say(
    "nothing is recorded, nothing is estimated",
    "недостаточно" in out.getvalue() and "мин" not in out.getvalue(),
)


# ── what the hub gets to know ──
def told(d):
    env = dict(os.environ, BW_LOG=d + "/log", BW_SYS=d + "/sys", BW_CONF=d + "/none")
    env["PATH"] = f"{d}/bin:{env['PATH']}"
    command = [sys.executable, "-I", ROOT + "/bin/battery-workout", "report", "--json"]
    return subprocess.run(command, env=env, capture_output=True, text=True)


with tempfile.TemporaryDirectory() as d:
    stop = dict(at="2027-01-02 09:00:00", cycle=0, phase="stop", why="батарея нагрелась до 41 °C")
    for name, text in {
        "log/phases.jsonl": "\n".join(map(json.dumps, [*made(12), stop])) + "\n",
        "log/samples.csv": (
            f"t,phase\n{time.time() - 60:.0f},idle,0,-7,11900,3940,4100,3860,22,1,1,0,0,1,0,-\n"
        ),
        "sys/class/power_supply/BAT1/technology": "Li-ion\n",
        "sys/class/power_supply/BAT1/charge_full_design": "3420000\n",
        "sys/class/power_supply/BAT1/serial_number": "SN481516\n",
        "sys/module/ec_sys/refcnt": "0\n",
        "bin/systemctl": "#!/bin/sh\necho ActiveState=active\necho NRestarts=2\n",
    }.items():
        os.makedirs(os.path.dirname(f"{d}/{name}"), exist_ok=True)
        with open(f"{d}/{name}", "w") as f:
            f.write(text)
    os.chmod(d + "/bin/systemctl", 0o755)
    p = told(d)
    r = json.loads(p.stdout or "{}")
    say(
        "report --json is one line of JSON, nothing missing",
        not p.returncode and p.stdout.count("\n") == 1 and len(p.stdout) < 64000 and "faults" not in r,
        "" if r else p,
    )
    say(
        "… about the battery, but not its serial number",
        r["battery"] == dict(technology="Li-ion", charge_full_design=3420000) and "481516" not in p.stdout,
    )
    say(
        "… the service, the modules, the settings, the last reading",
        (
            r["service"]["battery-workout"],
            r["modules"],
            r["settings"]["discharge_to_mv"],
            r["reading"]["cells"],
        )
        == (
            dict(ActiveState="active", NRestarts="2"),
            dict(ec_sys=True, acpi_call=False),
            3300,
            [3940, 4100, 3860],
        ),
    )
    say(
        "… and the cycles",
        (r["result"]["cycles"], r["result"]["verdict"], [*r["cycles"]])
        == (12, "flat", ["columns", *map(str, range(1, 13))])
        and dict(zip(r["cycles"]["columns"], r["cycles"]["12"]))["end"] == "3295/3800/3400"
        and r["stops"] == ["2027-01-02 09:00 батарея нагрелась до 41 °C"]
        and r["control"]["discharges"] == 12
        and not r["control"]["discharges_failed"],
    )
    with open(d + "/log/phases.jsonl", "a") as f:
        f.write(json.dumps(dict(at="2027-01-03 09:00:00", cycle=13, phase="discharge", started=True)) + "\n")
    r = json.loads(told(d).stdout or "{}")
    say(
        "a broken record costs only its part",
        list(r["faults"]) == ["cycles"] and "battery" in r and "stops" in r,
    )
    os.remove(d + "/log/phases.jsonl")
    os.remove(d + "/log/samples.csv")
    p = told(d)
    say(
        "before the first cycle there is a report too",
        not p.returncode and "faults" not in json.loads(p.stdout),
    )
sys.exit(bool(bad))
