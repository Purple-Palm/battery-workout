#!/usr/bin/env python3
"""Reads what battery-workout has recorded and answers one question: is the battery getting better?

battery-workout analyse      a table of all cycles, the trends and a verdict
"""

import glob, json, math, os, statistics as st, sys

LOG = os.environ.get("BW_LOG", "/var/log/battery-workout")
ENOUGH = 8  # comparable cycles needed before any verdict
# One number of the very first measurement was read in the middle of an update: the cells add up to 111 mV more than
# the pack. The log keeps it as it was.
FIX = {"2026-12-24 23:28:43": [3930, 4102, 3866]}
SURE = 0.02  # a trend counts only if luck would give it in fewer than 2 cases of 100
# How full a lithium cell of the 3.65 V kind is at a voltage (mV) measured at rest: the average of three published cells
# (NMC811 of Chen 2020, NMC532 of Mohtat 2020, NCA of Kim 2011, all in PyBaMM). Above 3.7 V each of them stays within
# 5 points of percent of it, so that is how exact the height of a level is.
REST_MV = (
    (3000, 0),
    (3200, 0.032),
    (3300, 0.073),
    (3400, 0.115),
    (3450, 0.150),
    (3500, 0.189),
    (3550, 0.249),
    (3600, 0.303),
    (3650, 0.381),
    (3700, 0.468),
    (3750, 0.537),
    (3800, 0.589),
    (3850, 0.645),
    (3900, 0.696),
    (3950, 0.746),
    (4000, 0.798),
    (4050, 0.849),
    (4100, 0.916),
    (4150, 0.964),
    (4200, 1),
)
# minutes the laptop still ran after the end of a discharge: measured once, 2026-12-25 11:03:28-11:09:04, used until
# newer measurements exist
TAIL = 5.5


def lines(path):
    out = []
    try:
        with open(path, errors="replace") as f:
            for line in f:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    pass  # a line cut by a power loss
    except OSError:
        pass
    return [r for r in out if isinstance(r, dict)]


def curves(path):
    return {r["at"]: r["curve"] for r in lines(path) if r.get("curve")}


def whole(r):
    """Did the discharge reach its end? One that was cut short says nothing about the capacity."""
    return not r["why"].startswith(("контроллер", "время", "разряд", "батарея", "ячейка")) and (
        not r["why"].startswith(("питание", "зарядка")) or min(r["end"]) < 3400
    )


def cycles(rows):
    """One dict per finished discharge, with the charge and the rests around it."""
    out = []
    cur = None
    run = 0
    calm = None
    for r in rows:
        p = r["phase"]
        if p in ("start", "plugged"):
            run += p == "start"
            cur = calm = None
        if p == "rest_first" or p == "rest_full":
            calm = None if r.get("interrupted") else r["seconds"]
        if r.get("interrupted") or r.get("top_up"):
            continue
        if p == "discharge" and r.get("started") and r["mah"] > 0 and r["seconds"] > 30:
            r["before"] = FIX.get(r["at"], r["before"])
            cur = dict(
                n=max(r["cycle"], out[-1]["n"] + 1 if out else 0),  # as in the log, but never the same twice
                run=run,
                at=r["at"],
                mah=r["mah"],
                wh=r["wh"],
                minutes=r["seconds"] / 60,
                load=r["mah"] / r["seconds"] * 3600,
                watts=r["wh"] / r["seconds"] * 3600,
                temp=r["temp"],
                ohm=r.get("ohm"),
                before=r["before"],
                end=r["end"],
                why=r["why"],
                ohm_avg=st.mean(r["ohm"]) if r.get("ohm") else None,
                spread=max(r["before"]) - min(r["before"]),
                calm=calm,
                whole=whole(r),
            )
            out.append(cur)
            calm = None
        elif cur and p == "rest_empty":
            cur["empty"] = r["cells"]
        elif cur and p == "charge":
            cur.update(
                charged=r["mah"],
                charge_min=r["seconds"] / 60,
                top=r["top"],
                pauses=r["pauses"],
                charge_why=r["why"],
            )
        elif cur and p == "balance":
            cur.update(levelled=r["seconds"] / 60, charged=cur.get("charged", 0) + r["mah"])
        elif cur and p == "rest_full":
            cur.update(full=r["cells"], gain=r.get("gain"))
            cur = None
    return out


def densest(cs, get, width):
    """The largest group whose values lie within `width(lowest)` of each other; the newer one if there are two."""
    v = sorted(cs, key=lambda c: (get(c), c["n"]))
    best = []
    i = 0
    for j in range(len(v)):
        while get(v[j]) > width(get(v[i])):
            i += 1
        if (
            j - i + 1 > len(best)
            or j - i + 1 == len(best)
            and max(c["n"] for c in v[i : j + 1]) > max(c["n"] for c in best)
        ):
            best = v[i : j + 1]
    return sorted(best, key=lambda c: c["n"])


def comparable(cs):
    """A heavier load (somebody works on the laptop) or a warmer battery changes the result by itself. So only the largest
    group of discharges with about the same current, temperature and end voltage is compared."""
    g = densest([c for c in cs if c["whole"]], lambda c: c["load"], lambda v: v * 1.33)
    g = densest(g, lambda c: c["temp"], lambda v: v + 6)
    return densest(g, lambda c: min(c["end"]), lambda v: v + 80)


def alike(cs):
    """For the difference between the cells only the rest before the discharge and the temperature matter, not the load."""
    g = densest([c for c in cs if c["calm"]], lambda c: c["calm"], lambda v: v * 1.3)
    return densest(g, lambda c: c["temp"], lambda v: v + 6)


def trend(xs, ys):
    """Robust line (median of all slopes) and the chance that such an order is pure luck (Mann-Kendall)."""
    if len(ys) > 240:
        k = math.ceil(len(ys) / 240)
        xs, ys = ([st.mean(v[i : i + k]) for i in range(0, len(v), k)] for v in (xs, ys))
    n = len(ys)
    if n < 3:
        return None
    s = 0
    slopes = []
    for i in range(n):
        for j in range(i + 1, n):
            slopes.append((ys[j] - ys[i]) / (xs[j] - xs[i]))
            s += (ys[j] > ys[i]) - (ys[j] < ys[i])
    slope = st.median(slopes)
    base = st.median(y - slope * x for x, y in zip(xs, ys))
    ties = [ys.count(v) for v in set(ys)]
    var = (n * (n - 1) * (2 * n + 5) - sum(t * (t - 1) * (2 * t + 5) for t in ties)) / 18
    z = 0 if not s or var <= 0 else (s - (1 if s > 0 else -1)) / math.sqrt(var)
    first, last = base + slope * xs[0], base + slope * xs[-1]
    return dict(
        slope=slope,
        base=base,
        p=math.erfc(abs(z) / math.sqrt(2)),
        change=(last - first) / first * 100 if first else 0,
        first=first,
        last=last,
        n=n,
    )


def judge(cs):
    """Three signs: capacity, resistance, difference between the cells. Each: way (up = better, down = worse, flat, few)
    and its trend."""
    same = comparable(cs)
    level = alike(cs)
    out = {}
    for key, group, good, least in (
        ("mah", same, 1, 5),
        ("ohm", [c for c in same if c["ohm_avg"]], -1, 5),
        ("spread", level, -1, 3),
    ):
        get = {"mah": lambda c: c["mah"], "ohm": lambda c: c["ohm_avg"], "spread": lambda c: c["spread"]}[key]
        t = trend([c["n"] for c in group], [get(c) for c in group])
        way = (
            "few"
            if len(group) < ENOUGH
            else (
                "up"
                if t["p"] < SURE and t["change"] * good >= least
                else "down" if t["p"] < SURE and t["change"] * good <= -least else "flat"
            )
        )
        out[key] = dict(way=way, n=len(group), trend=t, cycles={c["n"] for c in group})
    return out


def verdict(signs):
    """(good | bad | mixed | flat | few, one line, an explanation)"""
    m, o, s = (signs[k]["way"] for k in ("mah", "ohm", "spread"))
    ch = lambda k: f"{signs[k]['trend']['change']:+.0f} %".replace("-", "−")
    if m == "few" and o == "few":
        left = ENOUGH - signs["mah"]["n"]
        word = (
            "требуется ещё 1 сопоставимый цикл"
            if left == 1
            else f"требуется ещё {left} сопоставимых {'цикла' if left < 5 else 'циклов'}"
        )
        return (
            "few",
            "Данных недостаточно: " + word,
            (
                "Разброс ячеек уже уменьшается: " + ch("spread") + "."
                if s == "up"
                else "Сравниваются только разряды с близкими током и температурой."
            ),
        )
    if m == "up" and o != "down" or o == "up" and m != "down":
        return (
            "good",
            "Состояние батареи улучшается",
            "; ".join(
                t
                for t in (
                    m == "up" and f"ёмкость {ch('mah')}",
                    o == "up" and f"сопротивление {ch('ohm')}",
                    s == "up" and f"разброс ячеек {ch('spread')}",
                )
                if t
            ).capitalize()
            + ".",
        )
    if m == "down" and o != "up" or o == "down" and m != "up":
        return (
            "bad",
            "Состояние батареи ухудшается",
            "; ".join(
                t
                for t in (
                    m == "down" and f"ёмкость {ch('mah')}",
                    o == "down" and f"сопротивление {ch('ohm')}",
                )
                if t
            ).capitalize()
            + ". Продолжение циклов увеличивает износ.",
        )
    if "down" in (m, o):
        return (
            "mixed",
            "Показатели противоречивы",
            f"Ёмкость {ch('mah')}, сопротивление {ch('ohm')}. Требуется больше циклов.",
        )
    if s == "up":
        return (
            "level",
            "Ёмкость не изменилась, разброс ячеек уменьшается",
            f"Разброс {ch('spread')}. Чем он меньше, тем полнее заряжаются слабые ячейки.",
        )
    return "flat", "Изменений не выявлено", "Различия между циклами не превышают случайных."


def usual(cs, k=5):
    v = [c["minutes"] for c in cs if c["whole"]][-k:]
    return st.median(v) if v else None


def tail(rows):
    """Minutes from the end of a discharge until the laptop switches off."""
    v = [r["seconds"] / 60 for r in rows if r["phase"] == "died" and r.get("empty")]
    return st.median(v[-3:]) if v else TAIL


def full(mv):
    """0..1 for a voltage at rest."""
    if mv <= REST_MV[0][0]:
        return 0.0
    for (a, p), (b, q) in zip(REST_MV, REST_MV[1:]):
        if mv <= b:
            return p + (q - p) * (mv - a) / (b - a)
    return 1.0


class Gauge:
    """How full each cell really is. The voltage alone lies: under load a worn cell sags by half a volt, and afterwards it
    recovers for minutes although nothing flows into it. So the charge that flows is counted, and the voltage only
    corrects that, slowly and only while no current flows: after a discharge a cell holds at least what its voltage says,
    after a charge at most that, and after a quarter of an hour of rest just that."""

    def __init__(self, cs=()):
        self.v = None
        self.t = self.calm = self.way = 0
        self.learn(cs)

    def learn(self, cs):
        """From the last whole cycles: mAh per 100 % out of and into each cell, how full they get, and what is still
        inside when the weakest one gives up."""
        done = [
            c
            for c in cs
            if c["whole"] and c.get("empty") and min(a - b for a, b in zip(c["before"], c["empty"])) > 5
        ]
        mid = lambda v: [st.median(q) for q in zip(*v)]
        new = design()
        self.give = (
            mid(
                [[c["mah"] / (full(a) - full(b)) for a, b in zip(c["before"], c["empty"])] for c in done[-5:]]
            )
            or [new] * 16
        )
        back = [
            c
            for c in done[-5:]
            if c.get("full") and c.get("charged") and min(a - b for a, b in zip(c["full"], c["empty"])) > 5
        ]
        self.take = (
            mid([[c["charged"] / (full(a) - full(b)) for a, b in zip(c["full"], c["empty"])] for c in back])
            or self.give
        )
        self.top = mid([[full(v) for v in c["before"]] for c in done[-3:]])
        self.low = mid([[full(v) for v in c["empty"]] for c in done[-3:]])
        self.weak = done[-1]["end"].index(min(done[-1]["end"])) if done else None
        self.ohm = next((c["ohm"] for c in reversed(cs) if c["ohm"]), None)

    def feed(self, t, cur, cells):
        """One reading: seconds, mA (minus: the battery gives), mV of every cell. Returns how full they are, 0..1."""
        gap = t - self.t
        self.t = t
        if self.v is None or not 0 <= gap < 900 or len(cells) != len(self.v):
            self.v = [full(mv - cur * (self.ohm[i] if self.ohm else 0.1)) for i, mv in enumerate(cells)]
            self.way = 0
            self.calm = t
            return self.v
        if abs(cur) > 30:
            self.way = 1 if cur > 0 else -1
            self.calm = t
        mah = cur * min(gap, 60) / 3600
        k = min(1, gap / 120)
        rest = t - self.calm
        out = []
        for v, mv, per in zip(self.v, cells, self.take if cur > 0 else self.give):
            v += mah / per
            off = full(mv) - v
            if rest > 900 or rest and off * self.way < 0:
                v += (
                    off * k
                )  # slowly: the controller shows the sag of a new load two seconds before its current
            out.append(min(1.0, max(0.0, v)))
        self.v = out
        return out

    def left(self):
        """mAh until the weakest cell usually gives up; less than nothing when it already gave more than usual."""
        return (
            None
            if self.weak is None or not self.v
            else (self.v[self.weak] - self.low[self.weak]) * self.give[self.weak]
        )

    def share(self):
        """The same between the usual end of a discharge (0) and of a charge (1)."""
        return (
            None
            if self.weak is None or not self.v
            else min(
                1.0,
                max(
                    0.0,
                    (self.v[self.weak] - self.low[self.weak]) / (self.top[self.weak] - self.low[self.weak]),
                ),
            )
        )


def design():
    """Capacity of the battery when it was new, mAh."""
    for p in glob.glob("/sys/class/power_supply/BAT*/charge_full_design"):
        try:
            with open(p) as f:
                return int(f.read()) / 1000 or 3000
        except (OSError, ValueError):
            pass
    return 3000


def recent(d, seconds, now):
    """The last readings of samples.csv, one per 4 seconds or per change:
    (seconds, phase, mA, mV of every cell..., °C, mV of the whole battery)."""
    try:
        with open(os.path.join(d, "samples.csv"), "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 4000000))
            text = f.read().decode("utf-8", "replace").split("\n")[1:]
    except OSError:
        return []
    out = []
    last = (0, "")
    for l in text:
        v = l.split(",", 9)
        try:
            t = float(v[0])
            if t > now - seconds and (t - last[0] >= 4 or v[1] != last[1]):
                out.append((t, v[1], int(v[3]), int(v[5]), int(v[6]), int(v[7]), int(v[8]), int(v[4])))
                last = (t, v[1])
        except (ValueError, IndexError):
            pass
    return out


def filled(cs, live):
    """How full the battery is between the end of a discharge (0) and the end of a charge (1), judged by the phase alone."""
    p = live["phase"]
    part = live.get("part") or {}
    last = cs[-1] if cs else None
    if p == "rest_empty":
        return 0.0
    if p in ("rest_full", "balance"):
        return 1.0
    if not last:
        return None
    if p == "discharge":
        return max(
            0.0,
            1
            - (part.get("mah") or 0)
            / st.median(c["mah"] for c in ([c for c in cs if c["whole"]] or cs)[-5:]),
        )
    done = [c for c in cs if c.get("empty") and c["whole"]]
    if p == "charge" and live.get("cycle") and part:
        return min(1.0, (part.get("mah") or 0) / last["mah"])
    if not done:
        return None
    lo = st.median(c["empty"][0] for c in done[-5:])
    hi = st.median(c["before"][0] for c in done[-5:])
    v = live["cells"][0] - live["cur"] * 0.2  # the voltage without the drop on the inner resistance
    return min(1.0, max(0.0, (v - lo) / (hi - lo))) if hi > lo else None


def reserve(rows, cs, live, gauge=None):
    """Roughly how many minutes the laptop would last without the charger, and how full the battery is."""
    f = gauge.share() if gauge else None
    f = filled(cs, live) if f is None else f
    u = usual(cs)
    return (None, f) if f is None or not u else (f * u + tail(rows), f)


def main():
    d = sys.argv[1] if len(sys.argv) > 1 else LOG
    rows = lines(os.path.join(d, "phases.jsonl"))
    cs = cycles(rows)
    if not cs:
        print("Завершённых разрядов нет, данных для анализа недостаточно")
        return
    signs = judge(cs)
    v3 = lambda c: "/".join(f"{v / 1000:.3f}" for v in c) if c else "-"
    print(
        f"{'№':>3}  {'конец разряда':<16}  {'отдано':>6} {'мин':>5} {'Вт·ч':>6} {'ток мА':>6} {'Вт':>5}"
        f" {'°C':>3} {'принято':>7}   {'сопротивление Ом':<18} {'покой до разряда В':<19}"
        f" {'покой после В':<19} {'разброс':>7} {'выдержка':>9}    сравнение: ёмкость/разброс"
    )
    for c in cs:
        print(
            f"{c['n']:>3}  {c['at'][:16]}  {c['mah']:>6.1f} {c['minutes']:>5.1f} {c['wh']:>6.2f}"
            f" {c['load']:>6.0f} {c['watts']:>5.1f} {c['temp']:>3} {c.get('charged', 0) or 0:>7.0f}  "
            f" {'/'.join(f'{o:.3f}' for o in c['ohm']) if c['ohm'] else '-':<18} {v3(c['before']):<19}"
            f" {v3(c.get('empty')):<19} {c['spread']:>7} {(c['calm'] or 0) / 60:>9.0f}   "
            f" {'да' if c['n'] in signs['mah']['cycles'] else 'нет'}/{'да' if c['n'] in signs['spread']['cycles'] else 'нет'}"
            + (f"  балансировка {c['levelled']:.0f} мин" if c.get("levelled") else "")
            + ("" if c["whole"] else "  ПРЕРВАН: " + c["why"])
        )
    key, text, why = verdict(signs)
    print(f"\nЗаключение [{key}]: {text}. {why}")
    for k, name, u in (
        ("mah", "Ёмкость", "мА·ч"),
        ("ohm", "Сопротивление", "Ом"),
        ("spread", "Разброс ячеек", "мВ"),
    ):
        t = signs[k]["trend"]
        if t:
            print(
                f"  {name}: {t['first']:.3g} -> {t['last']:.3g} {u} ({t['change']:+.1f} %), циклов {t['n']}"
                f" (требуется {ENOUGH}), вероятность случайности p={t['p']:.3f}"
            )
    print(
        "  Ёмкость и сопротивление: наибольшая группа разрядов с близкими током (до 33 %), температурой"
        " (до 6 °C) и напряжением окончания (до 80 мВ). Разброс: одинаковые выдержка и температура."
    )
    done = [c for c in cs if c.get("empty") and c["whole"]]
    if len(done) > 2:
        k = [st.median((c["before"][i] - c["empty"][i]) / c["mah"] for c in done) for i in range(3)]
        a = done[0]["before"]
        print(
            "  Сближение слабых ячеек с ячейкой 2, мА·ч (по наклону мВ/мА·ч "
            + "/".join(f"{v:.2f}" for v in k)
            + "):"
        )
        pc = lambda v: "/".join(f"{full(mv) * 100:.0f}" for mv in v)
        for c in cs:
            q = [(c["before"][i] - a[i]) / k[i] for i in range(3)]
            print(
                f"    № {c['n']:>3} {c['at'][5:16]}  ячейка 1 {q[0] - q[1]:+6.1f}  ячейка 3"
                f" {q[2] - q[1]:+6.1f}  ({c['temp']} °C, выдержка {(c['calm'] or 0) / 60:.0f} мин)   заряд"
                f" ячеек {pc(c['before'])} % -> {pc(c['empty']) + ' %' if c.get('empty') else '?'}"
            )
        g = Gauge(cs)
        print(
            "  Заряд рассчитан по напряжению покоя с точностью около 5 процентных пунктов, разность между"
            " циклами точнее. На 1 % заряда ячейки отдают "
            + "/".join(f"{v / 100:.1f}" for v in g.give)
            + " мА·ч (новая батарея "
            + f"{design() / 100:.1f})"
        )
    print(
        f"  Автономная работа после полного заряда: ≈ {(usual(cs) or 0) + tail(rows):.0f} мин (из них"
        f" {tail(rows):.1f} после окончания разряда)"
    )
    for r in rows:
        if r["phase"] in ("stop", "unplugged", "plugged", "died") and not r.get("interrupted"):
            print(
                f"  {r['at'][:16]} "
                + {
                    "stop": "остановка: " + r.get("why", ""),
                    "unplugged": "питание отключено",
                    "plugged": (
                        f"питание подключено через {r.get('seconds', 0) / 60:.1f} мин, отдано"
                        f" {r.get('mah', 0):.0f} мА·ч"
                    ),
                    "died": f"ноутбук выключился через {r.get('seconds', 0) / 60:.1f} мин автономной работы",
                }[r["phase"]]
            )
    print(
        f"\nИсходные данные в {d}: phases.jsonl (этапы), curves.jsonl (кривые разрядов), samples.csv (все"
        " показания, старые упакованы в samples-until-*.gz), log.txt (текстовый журнал)"
    )


if __name__ == "__main__":
    main()
