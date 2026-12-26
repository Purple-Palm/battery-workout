"""Every screen and the analysis for the short and odd histories a new user has: nothing yet, only discharges that were
cut short, a laptop that died. Made-up records in a folder of their own; nothing real is read."""

import contextlib, io, json, os, re, shutil, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
d = tempfile.mkdtemp()
os.environ.update(BW_LOG=d, BW_RUN=d, BW_TOOL="/bin/false", HOME=d)
sys.path.insert(0, ROOT + "/lib")
sys.dont_write_bytecode = True
import model, ui

bad = 0


def check(name, ok, note=""):
    global bad
    bad += not ok
    print("PASS" if ok else "FAIL", name, "" if ok else note, flush=True)


def cycle(n, whole=True, **more):
    r = [
        dict(
            dict(
                phase="discharge",
                seconds=600 if whole else 200,
                mah=90 + n % 7 if whole else 30,
                wh=1,
                why="слабая ячейка достигла 3300 мВ" if whole else "питание отключено",
                started=True,
                before=[3940, 4100, 3880],
                ohm=[0.2, 0.17, 0.22],
                end=[3300, 3800, 3400] if whole else [3600, 3900, 3700],
                temp=22,
            ),
            **more,
        )
    ]
    if whole:
        r += [
            dict(phase="rest_empty", seconds=1200, cells=[3855, 4046, 3806], temp=22),
            dict(
                phase="charge",
                seconds=2400,
                mah=95,
                top=4260,
                pauses=70,
                why="ток заряда прекратился",
                temp=24,
            ),
            dict(phase="rest_full", seconds=1200, cells=[3940, 4100, 3880], gain=[85, 54, 74], temp=22),
        ]
    else:
        r += [dict(phase="unplugged", empty=False), dict(phase="plugged", seconds=90, mah=20)]
    return [dict(v, cycle=n) for v in r]


def dated(rows):
    """Ten minutes from one record to the next, up to now."""
    at = lambda i: time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - 600 * (len(rows) - i)))
    return [dict(v, at=at(i)) for i, v in enumerate(rows)]


start, stop = dict(phase="start", cycle=0), dict(phase="stop", cycle=0, why="остановлено вручную")
dead = [dict(phase="unplugged", cycle=0), dict(phase="died", cycle=0, seconds=300, cells=[3100, 3500, 3200])]
# the numbers the table has to show, and how many cycles the charts speak of
for name, rows, numbers, total in (
    ("nothing yet", [], [], None),
    ("started and stopped", [start, stop], [], None),
    ("one discharge, cut short", [start, *cycle(1, False), stop], [1], "1 цикл с "),
    ("two, both cut short", [start, *cycle(1, False), start, *cycle(2, False)], [1, 2], "2 цикла с "),
    (
        "cut short, in the words of version 1",
        [start, *cycle(1, False, why="зарядка отключена")],
        [1],
        "1 цикл с ",
    ),
    ("one whole, one cut short", [start, *cycle(1), *cycle(2, False)], [1, 2], "2 цикла с "),
    ("the resistance is not known", [start, *cycle(1, ohm=None), stop], [1], "1 цикл с "),
    ("died without the charger", [start, *cycle(1), *dead], [1], "1 цикл с "),
    ("a measurement before the first cycle", [start, *cycle(0), stop], [0], None),
    ("... and two cycles after it", [start, *cycle(0), *cycle(1), *cycle(2)], [0, 1, 2], "2 цикла с "),
    ("fifty cycles", [start, *sum(map(cycle, range(1, 51)), [])], [*range(1, 51)], "50 циклов с "),
):
    with open(d + "/phases.jsonl", "w") as f:
        f.writelines(json.dumps(r) + "\n" for r in dated(rows))
    wrong = []
    live = dict(t=time.time(), ac=1, cur=0, volt=11900, temp=22, cells=[3940, 4096, 3870], phase="idle")
    for w, h in ((84, 24), (135, 38)):
        for tab, title in enumerate(ui.TABS):
            try:
                c = ui.offscreen(tab, w, h, dict(live))
            except Exception as e:
                wrong.append(f"{title} {w}x{h}: {type(e).__name__}: {e}")
                continue
            said = re.search(r"\d+ цикл\S* с ", "".join(c.ch[4]))
            if tab == 1 and w == 135 and (said and said[0]) != total:
                wrong.append(f"charts: {said and said[0]}")
            if tab == 2 and numbers and "".join(c.ch[6][4:9]).strip() != str(numbers[-1]):
                wrong.append("table: " + "".join(c.ch[6]))
    got = [q["n"] for q in model.cycles(model.lines(d + "/phases.jsonl"))]
    if got != numbers:
        wrong.append(f"numbers {got}")
    sys.argv = ["model.py", d]
    try:
        with contextlib.redirect_stdout(io.StringIO()) as out:
            model.main()
        if ("мин" in out.getvalue()) != bool(numbers):
            wrong.append("the analysis: " + out.getvalue())
    except Exception as e:
        wrong.append(f"the analysis: {type(e).__name__}: {e}")
    check(name, not wrong, wrong)
text = "Пробел: запуск циклов. Перед первым разрядом батарея зарядится полностью. Окно можно закрыть."
hints = [ui.fit(text, w, 2) for w in range(24, 120)]
check(
    "a hint without enough room loses whole sentences, not its last word",
    all(len(h) < 3 and h[-1].endswith(".") for h in hints) and " ".join(hints[-1]) == text,
)
shutil.rmtree(d)
sys.exit(bool(bad))
