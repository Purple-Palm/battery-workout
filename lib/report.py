"""battery-workout report --json: what Purple Palm Dev Hub may send to the developer once a day, if the user has allowed it.

Nothing is changed for it, and only what is listed here gets out: no serial number, no name of the computer or of anybody who
uses it. A part that cannot be read is left out, and `faults` names it.
"""

import glob, os, subprocess, time
import model

SYS = os.environ.get("BW_SYS", "/sys")  # only for the tests
# as the kernel calls them; the serial number is not among them
BATTERY = """manufacturer model_name technology status capacity cycle_count voltage_min_design voltage_now current_now
    charge_full_design charge_full charge_now energy_full_design energy_full energy_now""".split()
UNITS = "battery-workout", "battery-normal-mode"
ASK = "ActiveState,SubState,Result,NRestarts,UnitFileState"
CYCLE = """at whole mah wh minutes load temp ohm before end empty charged charge_min top pauses full why
    charge_why""".split()
CYCLES, STOPS = 20, 10  # the last ones: 20 cycles are more than a day


def battery():
    """What the kernel says about it."""
    out = {}
    for name in BATTERY:
        for path in sorted(glob.glob(f"{SYS}/class/power_supply/BAT*/{name}"))[:1]:
            try:
                with open(path) as f:
                    v = f.read().strip()
            except OSError:
                continue  # some of them exist and give no answer
            out[name] = int(v) if v.lstrip("-").isdecimal() else v
    return out


def service():
    out = {}
    for unit in UNITS:
        r = subprocess.run(["systemctl", "show", unit, "-p", ASK], capture_output=True, text=True, timeout=5)
        out[unit] = dict(l.split("=", 1) for l in r.stdout.split("\n") if "=" in l)
    return {k: v for k, v in out.items() if v}


def modules():
    """Without these nothing leads to the battery."""
    return {m: os.path.exists(f"{SYS}/module/{m}") for m in ("ec_sys", "acpi_call")}


def reading(log):
    """The last one, whoever has asked for it: the cycles or the window."""
    for t, phase, cur, *cells, temp, volt in model.recent(log, 30 * 86400, time.time())[-1:]:
        at = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t))
        return dict(at=at, phase=phase, cur=cur, cells=cells, temp=temp, volt=volt)


def control(rows):
    """Does the firmware do what it is asked for? A slip is a return to charging in the middle of a discharge."""
    out = [r for r in rows if r["phase"] == "discharge" and not r.get("interrupted")]
    back = [r for r in rows if r["phase"] == "charge" and not r.get("interrupted") and not r.get("top_up")]
    return dict(
        way="HP WMI 0x2B, SBCO",
        discharges=len(out),
        discharges_failed=sum(not r.get("started") for r in out),
        slips=sum(r.get("slips", 0) for r in out),
        charges=len(back),
        charges_failed=sum(not r.get("started") for r in back),
    )


def result(rows, cs):
    """What the cycles have shown so far."""
    signs = model.judge(cs)
    key, text, why = model.verdict(signs)
    done = [c["mah"] for c in cs if c["whole"]]
    gauge = model.Gauge(cs)
    out = dict(verdict=key, text=f"{text}. {why}", cycles=len(cs), first=cs[0]["at"], last=cs[-1]["at"])
    if done:
        out.update(best_mah=max(done), last_mah=done[-1], minutes=model.usual(cs) + model.tail(rows))
    if gauge.weak is not None:
        out.update(
            weak_cell=gauge.weak + 1, cells_mah=[round(v) for v in gauge.give]
        )  # what each of them still holds
    out["trends"] = {
        k: dict(way=v["way"], cycles=v["n"], **{q: v["trend"][q] for q in ("change", "p") if v["trend"]})
        for k, v in signs.items()
    }
    return out


def short(v):
    if isinstance(v, float):
        return round(v, 3)
    if isinstance(v, dict):
        return {k: short(q) for k, q in v.items() if q not in (None, "")}
    return [short(q) for q in v] if isinstance(v, (list, tuple)) else v


def collect(log, settings):
    """Everything, ready for JSON. log: the folder of the records."""
    rows, cs = model.lines(os.path.join(log, "phases.jsonl")), []

    def cycles():
        """A table with a line for every cycle, called by its number."""
        cs.extend(model.cycles(rows))
        cell = lambda v: "/".join(f"{q:g}" for q in v) if isinstance(v, list) else v
        table = {c["n"]: [cell(c.get(k)) for k in CYCLE] for c in cs[-CYCLES:]}
        return dict(columns=CYCLE) | table if table else None

    parts = dict(
        battery=battery,
        service=service,
        modules=modules,
        settings=lambda: settings,
        reading=lambda: reading(log),
        control=lambda: control(rows) if rows else None,
        cycles=cycles,
        result=lambda: result(rows, cs) if cs else None,
        stops=lambda: [f"{r['at'][:16]} {r['why']}" for r in rows if r["phase"] == "stop"][-STOPS:],
    )
    out, faults = dict(report=1), {}
    for name, part in parts.items():
        try:
            v = short(part())
        except Exception as e:
            at = e.__traceback__
            while at.tb_next:
                at = at.tb_next
            faults[name] = (
                f"{type(e).__name__}, {os.path.basename(at.tb_frame.f_code.co_filename)}:{at.tb_lineno}"
            )
        else:
            if v:
                out[name] = v
    return out | (dict(faults=faults) if faults else {})
