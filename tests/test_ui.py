"""Drives the real window program in a pseudo-terminal against a fake tool; the battery and the settings of the user
are not touched. Needs python-pexpect.
python3 test_ui.py [1|2]: one of the halves, they can run at the same time; without a number both."""

import json, os, re, shutil, subprocess, sys, tempfile, threading, time, pexpect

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
env = dict(
    os.environ,
    HOME=d + "/home",
    XDG_RUNTIME_DIR=d + "/run",
    BW_LOG=d + "/log",
    BW_RUN=d + "/run",
    BW_TOOL=d + "/tool",
    BW_SCREENS=d + "/screen*",
    PYTHONDONTWRITEBYTECODE="1",
)


def check(name, ok):
    print("PASS" if ok else "FAIL", name, flush=True)
    ok or bad.append(name)


def shown(seconds=0.8):
    end = time.time() + seconds
    t = ""
    while time.time() < end:
        try:
            t += p.read_nonblocking(65536, 0.1)
        except pexpect.TIMEOUT:
            pass
        except pexpect.EOF:
            break
    return re.sub(r"\x1b\[[0-9;?]*[a-zA-Z]", "", t)


def called():
    return open(calls).read().split("\n")


def prefs():
    return json.load(open(d + "/home/.config/battery-workout.json"))


def start():
    return pexpect.spawn(
        sys.executable, [ROOT + "/lib/ui.py"], env=env, dimensions=(32, 112), encoding="utf-8", timeout=8
    )


auto = d + "/home/.config/autostart/battery-workout.desktop"
if half == ["1"]:
    open(d + "/broken", "w").close()
    p = start()
    check("it says why the battery cannot be read", "Не загружен модуль ядра" in shown(3))
    p.send("q")
    p.expect(pexpect.EOF)
    p.close()
    os.remove(d + "/broken")
    p = start()
    t = shown(3.5)
    check(
        "without cycles: a live reading, the charge of every cell and how long the laptop would last",
        "3,940 В" in t
        and "74 %" in t
        and "91 %" in t
        and "66 %" in t
        and "Обычный режим" in t
        and "автономной работы" in t
        and "Запустить" in t,
    )
    p.send("\x1b[<35;10;10M")
    t = shown()
    check(
        "the mouse on a cell tells more about it", "Ячейка 1" in t and "Слабая ячейка" in t and "200 мОм" in t
    )
    p.send("\x1b[<0;40;10M\x1b[<0;40;10m")
    shown(0.4)
    p.send("\x1b[<35;110;1M")
    shown(0.3)
    p.send("2")
    t = shown(1.2)
    check("charts: a clear rise is recognised", "улучшается" in t)
    p.send("\x1b[A")
    t = shown()
    check("discharge curves", "лучший" in t)
    p.send("3")
    t = shown()
    check("table of cycles", "26.12 14:00" in t)
    p.send("\x1b[B")
    shown(0.4)
    p.send("4")
    shown(0.6)
    p.send("\x1b[B\x1b[C")
    shown(1.5)
    check("a setting is saved once, with one call", called().count("set discharge_to_mv=3350") == 1)
    p.send("\x1b[D" * 9)
    shown(1.5)
    check(
        "never below the limit",
        "set discharge_to_mv=3200" in called() and not any("=31" in v for v in called()),
    )
    p.send("\x1b[B" * 6 + "\x1b[C")
    shown(0.5)
    off = not os.path.exists(auto) and prefs()["autostart"] == 0
    p.send("\x1b[C")
    shown(0.5)
    check(
        "icon after login: off and on again",
        off and "--tray" in open(auto).read() and prefs()["autostart"] == 1,
    )
    p.send("\x1b[B\x1b[C")
    shown(0.5)
    check("notifications can be switched off", prefs()["notify"] == 0)
    p.send("\x1b[<0;105;2M")
    t = shown()
    check("mouse opens the journal", "Разряд, цикл" in t)
    p.send("\x1b[<65;50;20M\x1b[<64;50;20M\x1b[<35;60;12M\x1b[I\x1b[O")
    shown(0.4)
    open(d + "/log/phases.jsonl", "a").write(
        "\n"
        + json.dumps(dict(at="2026-12-27 00:00:00", cycle=99, phase="rest_full", seconds=5, cells=None))
        + "\n"
    )
    p.send("5")
    t = shown(1.6)
    check(
        "a broken record does not close the window", p.isalive() and "На выполнение циклов это не влияет" in t
    )
    p.send("1")
    t = shown(1)
    check("... and the other screens work", "3,940 В" in t)
    p.setwinsize(20, 60)
    t = shown(1)
    check("a small window says so", "Окно слишком маленькое" in t)
    p.setwinsize(40, 150)
    shown(0.5)
    p.send("й")
    p.expect(pexpect.EOF)
    p.close()
    check("Q on the Russian layout closes the window", p.exitstatus == 0)
    check("… without stopping anything", "stop" not in called())
    time.sleep(2.2)
    check(
        "no helper left behind", not subprocess.run(["pgrep", "-f", d + "/tool"], capture_output=True).stdout
    )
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
            time.sleep(0.3)

    threading.Thread(target=engine, daemon=True).start()
    time.sleep(0.4)
    p = start()
    t = shown(3.5)
    check(
        "running cycles are shown",
        "Заряд" in t and "цикл 15" in t and "Остановить" in t and "окно можно закрыть" in t,
    )
    state.update(phase="discharge", cur=-530, since=time.time())
    t = shown(1.8)
    check("the phase changes by itself", "Разряд" in t and "работает от батареи" in t)
    open(d + "/log/phases.jsonl", "a").write(
        "\n" + json.dumps(dict(rows[1], at="2026-12-26 20:00:00", cycle=15, mah=140)) + "\n"
    )
    t = shown(2.2)
    check("a finished discharge is announced", "Разряд завершён: 140 мА·ч" in t)
    state.update(phase="unplugged", ac=0, cur=-700)
    t = shown(1.8)
    check("without the charger", "ожидание питания" in t)
    open(d + "/run/battery-workout-visible", "w").write("0")
    shown(1)
    n = len(shown(1.5))
    check("nothing is drawn while hidden in the tray", n == 0)
    open(d + "/run/battery-workout-visible", "w").write("1")
    t = shown(1)
    check("… and it wakes up again", len(t) > 0)
    open(d + "/screen1", "w").write("Off\n")
    shown(1)
    n = len(shown(1.2))
    open(d + "/screen1", "w").write("On\n")
    t = shown(1)
    check("nothing is drawn while the screen is off", n == 0 and len(t) > 0)
    p.send("\x1b[<0;8;31M")
    shown(1)
    check("the button stops the cycles", "stop" in called())
    on = False
    time.sleep(0.4)
    os.remove(d + "/run/state.json")
    t = shown(3)
    check("stopped cycles are shown", "Циклы остановлены" in t and "Запустить" in t)
    p.send(" ")
    shown(0.8)
    check("space starts them", "start" in called())
    check("... but it does not claim that they run when they do not", "Циклы не выполняются" in shown(9))
    p.close(force=False)
    time.sleep(0.3)
    check("closing the terminal ends the program", not p.isalive())
    check("… and does not stop the cycles", called().count("stop") == 1)
    open(d + "/end", "w").close()
    time.sleep(0.6)
shutil.rmtree(d)
sys.exit(bool(bad))
