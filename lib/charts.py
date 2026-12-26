"""What only Battery Workout draws: its colours, value cards, big digits, charts, and the battery itself. Nothing here knows
where the numbers come from. What the programs of Purple Palm have in common is in draw.py and window.py.

The big digits and the shades of the battery are made of half cells, '▀' with two colours. The levels in the battery end in
'▁▂▃▄▅▆▇', eighths of a row: exact enough to be read like a gauge.
"""

from draw import BG, PANEL, PANEL2, POPUP, WHITE, Ramp, lerp, pal

CYAN, BLUE, VIOLET = pal("#00d2ff", "#4f7bff", "#8b5cff")
CELL = pal("#00f5c4", "#4f7bff", "#ff5ca8")  # the three cells of the battery, everywhere the same
CHARGE = Ramp("#3ddc84", "#00f5c4", "#7cffb2", "#00f5c4")
REST = Ramp("#3d8bff", "#00d2ff", "#4f7bff", "#00d2ff")
DRAIN = Ramp("#ff9f43", "#ffd166", "#ff7a59", "#ff5ca8")
LEVEL = Ramp("#8b5cff", "#00d2ff", "#d65cff", "#4f7bff")
IDLE = Ramp("#4f7bff", "#8b5cff", "#4f7bff", "#00d2ff")
ALONE = Ramp("#ffc457", "#ff9f43", "#ffd166", "#ff9f43")
HOT = Ramp("#ff5c7a", "#ff8f5c", "#ff3d6e", "#ff8f5c")
STILL = (*BG[:2], BG[2])  # looks like BG but is not the same object, and sky() goes by that


def still(c, x, y, w, h):
    """No stars and no waves here: in a chart they would look like readings."""
    for row in c.bg[max(0, y) : max(0, y + h)]:
        for i in range(max(0, x), min(c.w, x + w)):
            if row[i] is BG:
                row[i] = STILL


def card(c, x, y, w, h, col=None, hot=False):
    """A plate for one value; the chosen one has a tint of its colour and a bright left edge."""
    c.panel(x, y, w, h, lerp(PANEL, col, 0.2) if col else PANEL2 if hot else PANEL)
    for j in range(y + 1, y + h - 1):
        if col:
            c.put(x, j, "▌", col)


def box(c, x, y, w, h, col, title="", tint=WHITE, bg=POPUP):
    """A framed note above everything else; the title stands in its upper line."""
    c.fill(x, y, w, h, bg)
    c.frame(x, y, w, h, col, bg)
    if title:
        c.put(x + 2, y, f" {title} ", tint, bold=True)


# ── big digits, 6x8 pixels ──
FONT = {
    "0": ".####.##..####..####..####..####..####..##.####.",
    "1": "..##...###....##....##....##....##....##..######",
    "2": ".####.##..##....##...##...##...##...##....######",
    "3": ".####.##..##....##..###.....##....####..##.####.",
    "4": "...##...###..####.##.##.##.##.######...##....##.",
    "5": "########....##....#####.....##....####..##.####.",
    "6": ".####.##..####....#####.##..####..####..##.####.",
    "7": "######....##...##....##...##....##....##....##..",
    "8": ".####.##..####..##.####.##..####..####..##.####.",
    "9": ".####.##..####..##.#####....##....####..##.####.",
}


def big(c, x, y, text, ramp, t=0):
    """Draws digits and ':' four rows high; returns the column after them."""
    for ch in text:
        if ch == ":":
            m, w = ["..", "..", "##", "##", "..", "##", "##", ".."], 2
        else:
            g = FONT[ch]
            m, w = [g[i : i + 6] for i in range(0, 48, 6)], 6
        c.pixels(
            x,
            y,
            [
                [
                    lerp(ramp((x + i) / 70 - t), WHITE, 0.34 - 0.06 * j) if p == "#" else None
                    for i, p in enumerate(r)
                ]
                for j, r in enumerate(m)
            ],
        )
        x += w + 1
    return x


# ── charts ──
DOT = ((1, 8), (2, 16), (4, 32), (64, 128))


def plot(c, x, y, w, h, series, lo, hi, x0, x1):
    """Lines out of braille dots, 2x4 per cell; series of (points, colour); a point with None breaks the line."""
    if hi <= lo or x1 <= x0 or w < 2:
        return
    kx = (w * 2 - 1) / (x1 - x0)
    ky = (h * 4 - 1) / (hi - lo)
    dots = {}
    for pts, col in series:
        last = None
        for px, py in pts:
            if py is None:
                last = None
                continue
            a = (px - x0) * kx
            b = min(h * 4 - 1, max(0, (hi - py) * ky))
            if a < -2 or a > w * 2 + 1:
                last = None
                continue
            n = int(max(abs(a - last[0]), abs(b - last[1]))) + 1 if last else 1
            u0, v0 = last or (a, b)
            for i in range(1 if last else 0, n + 1):
                u = int(u0 + (a - u0) * i / n + 0.5)
                v = int(v0 + (b - v0) * i / n + 0.5)
                q = (u >> 1, v >> 2)
                dots[q] = (dots.get(q, (0,))[0] | DOT[v & 3][u & 1], col)
            last = (a, b)
    for (i, j), (m, col) in dots.items():
        if 0 <= i < w:
            c.put(x + i, y + j, chr(0x2800 + m), col)


def bins(pts, x0, x1, n):
    """Averages many (x, y) into at most n points; a hole in the data stays a hole."""
    if len(pts) <= n:
        return pts
    k = n / (x1 - x0)
    out = []
    cur = None
    sx = sy = m = 0
    for px, py in pts:
        b = int((px - x0) * k)
        if py is None or b != cur:
            if m:
                out.append((sx / m, sy / m))
            sx = sy = m = 0
            cur = b
            if py is None:
                out.append((px, None))
                continue
        sx += px
        sy += py
        m += 1
    if m:
        out.append((sx / m, sy / m))
    return out


def under(c, x, y, w, h, pts, col, lo, hi, x0, x1, k=0.30):
    """A soft glow below a line, in steps of half a row: the closer to the line, the brighter."""
    if len(pts) < 2:
        return
    j = 0
    for i in range(x, x + w):
        q = x0 + (x1 - x0) * (i - x + 0.5) / w
        while j < len(pts) - 2 and pts[j + 1][0] < q:
            j += 1
        (ax, ay), (bx, by) = pts[j], pts[j + 1]
        if ay is None or by is None or q < ax or q > bx:
            continue
        v = ay + (by - ay) * (q - ax) / ((bx - ax) or 1)
        top = (hi - v) / (hi - lo) * h * 2
        glow = (
            lambda e: k
            * min(1, max(0, e + 1 - top))
            * min(1, max(0, 1 - (e - top) / (h * 2 - top + 1))) ** 1.6
        )
        for r in range(max(0, int(top) // 2), h):
            back = c.bg[y + r][i]
            high, low = lerp(back, col, glow(r * 2)), lerp(back, col, glow(r * 2 + 1))
            c.bg[y + r][i] = low
            if c.ch[y + r][i] == " ":
                c.ch[y + r][i] = "▀"
                c.fg[y + r][i] = high


def spark(c, x, y, w, vals, col, h=1):
    """A tiny line chart without axes."""
    v = [q for q in vals if q is not None]
    if len(v) < 2:
        return
    lo, hi = min(v), max(v)
    pad = max((hi - lo) * 0.1, abs(hi) * 0.002, 1e-6)
    plot(c, x, y, w, h, [([(i, q) for i, q in enumerate(vals)], col)], lo - pad, hi + pad, 0, len(vals) - 1)


# ── the battery ──
def battery(c, x, y, h, tw, cells, foot, wall, beat=0, way=0):
    """Cells side by side in a thin case, `h` rows high with `foot` free rows for text at the bottom; the cap sticks out
    one row above. Returns the width.
    cells: (how full, what will stay inside, colour), 0..1, each a column `tw` wide. What it will still give shines, most
    of all at the surface; what stays inside is dim. Edges are exact to an eighth of a row.
    way: 1 charging, -1 giving, 0 at rest; beat: the step of the light that runs along with the current.
    """
    W = len(cells) * (tw + 1) + 3
    N = h - 2 - foot
    cap = W // 4
    cap += (W - cap) % 2
    mid = x + (W - cap) // 2
    c.frame(x, y, W, h, wall)
    c.put(mid, y - 1, "╭" + "─" * (cap - 2) + "╮", wall)
    c.put(mid, y, "┴" + "─" * (cap - 2) + "┴", wall)
    head = beat % (N * 2 + 12)  # in half rows, like the shades
    head = head if way > 0 else N * 2 + 11 - head
    for n, (v, low, col) in enumerate(cells):
        q = x + 2 + n * (tw + 1)
        top = max(1, min(N * 8, round(v * N * 8)))
        cut = min(top, round(low * N * 8))
        slot = lerp(BG, col, 0.09)

        def tone(e):
            """The colour `e` eighths of a row above the bottom."""
            if e >= top:
                return slot
            late = (head - e // 4) * way
            lit = 1 - late / 6 if way and 0 <= late < 6 else 0
            if e < cut:
                return lerp(BG, col, 0.19 + 0.21 * e / cut + 0.22 * lit)
            return lerp(lerp(BG, col, 1 - 0.38 * min(1, (top - e) / 56)), WHITE, 0.45 * lit)

        for r in range(N):
            t = min(8, max(0, top - r * 8))
            k = min(8, max(0, cut - r * 8))
            if 0 < t < 8 and not (0 < k < t and k > 8 - t):  # the surface
                f, b, ch = tone(top - 1), slot, 0x2580 + t
            elif 0 < k < 8 and k < t:  # where the rest begins that stays inside
                f, b, ch = tone(cut - 1), tone(cut), 0x2580 + k
            else:
                f, b, ch = tone(r * 8 + 6), tone(r * 8 + 2), 0x2580
            c.put(q, y + N - r, chr(ch) * tw, f, b)
        r = (top + 7) // 8
        text = f"{v * 100:.0f} %"
        if r < N:  # the number stands on the level, or in it when there is no room above
            c.put(q, y + N - r, " " * tw, slot, slot)
            c.center(y + N - r, text, WHITE, q, tw, bold=True)
        else:
            r = N - 2
            c.put(q, y + N - r, " " * tw, slot, tone(r * 8 + 4))
            c.center(y + N - r, text, BG if cut <= r * 8 else WHITE, q, tw, bold=True)
    return W
