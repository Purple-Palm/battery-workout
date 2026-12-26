"""Drawing in the terminal: colours, a canvas of cells, half-cell pixels, charts, the battery itself.
Nothing here knows where the numbers come from.

A cell is about twice as tall as wide, so '▀' with two colours gives two nearly square pixels: the big digits are made of them.
The battery is built of '▁▂▃▄▅▆▇', eighths of a row: sharp, and exact enough to be read like a gauge.
"""

import math


# ── colours: the palette of Arch Update ──
def rgb(h):
    return tuple(int(h[i : i + 2], 16) for i in (1, 3, 5))


def pal(*c):
    return [rgb(x) for x in c]


BG, PANEL, PANEL2, TRACK, FAINT, MUTED, DIM, TEXT, WHITE = pal(
    "#0b0e17", "#121829", "#1a2238", "#1a2034", "#2a3147", "#56617f", "#7c87a6", "#c9d1e3", "#ffffff"
)
GOOD, WARN, BAD, PINK, CYAN, BLUE, VIOLET = pal(
    "#3ddc84", "#ffc457", "#ff5c7a", "#ff5ca8", "#00d2ff", "#4f7bff", "#8b5cff"
)
CELL = pal("#00f5c4", "#4f7bff", "#ff5ca8")  # the three cells of the battery, everywhere the same


def lerp(a, b, t):
    if t <= 0:
        return a
    if t >= 1:
        return b
    return (int(a[0] + (b[0] - a[0]) * t), int(a[1] + (b[1] - a[1]) * t), int(a[2] + (b[2] - a[2]) * t))


def ease(t):
    return 1 - (1 - min(1, max(0, t))) ** 3


class Ramp:
    """A closed ring of colours, looked up instead of computed: ramp(0.37)."""

    N = 192

    def __init__(self, *c):
        p = pal(*c)
        n = len(p)
        self.c = [
            lerp(p[int(i * n / self.N)], p[(int(i * n / self.N) + 1) % n], i * n / self.N % 1)
            for i in range(self.N)
        ]
        self.main = p[0]
        self.bright = p[1 % n]

    def __call__(self, x):
        return self.c[int(x * self.N) % self.N]


ARCH = Ramp("#1793d1", "#4f7bff", "#8b5cff", "#d65cff", "#ff5ca8", "#8b5cff", "#4f7bff")
CHARGE = Ramp("#3ddc84", "#00f5c4", "#7cffb2", "#00f5c4")
REST = Ramp("#3d8bff", "#00d2ff", "#4f7bff", "#00d2ff")
DRAIN = Ramp("#ff9f43", "#ffd166", "#ff7a59", "#ff5ca8")
LEVEL = Ramp("#8b5cff", "#00d2ff", "#d65cff", "#4f7bff")
IDLE = Ramp("#4f7bff", "#8b5cff", "#4f7bff", "#00d2ff")
ALONE = Ramp("#ffc457", "#ff9f43", "#ffd166", "#ff9f43")
HOT = Ramp("#ff5c7a", "#ff8f5c", "#ff3d6e", "#ff8f5c")


class Canvas:
    """A frame of cells; `changes` gives only what differs from the previous frame: (row, column, text) for each row."""

    def __init__(self, w, h):
        self.w, self.h = w, h
        self.old = [None] * h
        self.clear()

    def clear(self):
        w = self.w
        self.ch = [[" "] * w for _ in range(self.h)]
        self.fg = [[TEXT] * w for _ in range(self.h)]
        self.bg = [[BG] * w for _ in range(self.h)]
        self.bd = [[False] * w for _ in range(self.h)]
        self.hits = []

    def snap(self):
        return [
            (a[:], b[:], c[:], d[:]) for a, b, c, d in zip(self.ch, self.fg, self.bg, self.bd)
        ], self.hits[:]

    def restore(self, k):
        self.ch, self.fg, self.bg, self.bd = ([r[i][:] for r in k[0]] for i in range(4))
        self.hits = k[1][:]

    def put(self, x, y, text, fg=TEXT, bg=None, bold=False):
        if not 0 <= y < self.h:
            return
        ch, f, b, d = self.ch[y], self.fg[y], self.bg[y], self.bd[y]
        for i, c in enumerate(text, x):
            if 0 <= i < self.w:
                ch[i] = c
                f[i] = fg
                d[i] = bold
                if bg:
                    b[i] = bg

    def center(self, y, text, fg=TEXT, x=0, w=None, **k):
        self.put(x + ((w or self.w) - len(text)) // 2, y, text, fg, **k)

    def right(self, x, y, text, fg=TEXT, **k):
        self.put(x - len(text), y, text, fg, **k)

    def sweep(self, x, y, text, ramp, t=0, span=60, bold=True, k=1):
        for i, c in enumerate(text):
            self.put(x + i, y, c, lerp(BG, ramp(i / span - t), k), bold=bold)

    def fill(self, x, y, w, h, col):
        for j in range(max(0, y), min(self.h, y + h)):
            for i in range(max(0, x), min(self.w, x + w)):
                self.ch[j][i] = " "
                self.bg[j][i] = col

    def panel(self, x, y, w, h, col=PANEL):
        """A filled rounded plate; its first and last rows are half a cell high."""
        self.put(x, y, "▗" + "▄" * (w - 2) + "▖", col)
        self.fill(x, y + 1, w, h - 2, col)
        self.put(x, y + h - 1, "▝" + "▀" * (w - 2) + "▘", col)

    def frame(self, x, y, w, h, col, bg=None):
        self.put(x, y, "╭" + "─" * (w - 2) + "╮", col, bg)
        self.put(x, y + h - 1, "╰" + "─" * (w - 2) + "╯", col, bg)
        for j in range(1, h - 1):
            self.put(x, y + j, "│", col, bg)
            self.put(x + w - 1, y + j, "│", col, bg)

    def badge(self, x, y, text, col, bg=None, k=0.24):
        """A pill; returns the column after it."""
        tint = bg or lerp(BG, col, k)
        self.put(x, y, "▐", tint)
        self.put(x + 1, y, text, col, tint, True)
        self.put(x + 1 + len(text), y, "▌", tint)
        return x + len(text) + 2

    def hit(self, x, y, w, key, h=1):
        self.hits.append((x, y, w, h, key))

    def pixels(self, x, y, img):
        """img: rows of colours or None (transparent), two rows per cell."""
        for j in range(0, len(img) - 1, 2):
            yy = y + j // 2
            if not 0 <= yy < self.h:
                continue
            ch, f, b = self.ch[yy], self.fg[yy], self.bg[yy]
            for i, (p, q) in enumerate(zip(img[j], img[j + 1]), x):
                if p is None and q is None or not 0 <= i < self.w:
                    continue
                if p == q:
                    ch[i] = " "
                    b[i] = p
                elif p is None:
                    ch[i] = "▄"
                    f[i] = q
                elif q is None:
                    ch[i] = "▀"
                    f[i] = p
                else:
                    ch[i] = "▀"
                    f[i] = p
                    b[i] = q

    def dim(self, k, y0=0, y1=None):
        """Fades rows towards the background (screens appear this way)."""
        for j in range(y0, self.h if y1 is None else y1):
            self.fg[j] = [lerp(BG, c, k) for c in self.fg[j]]
            self.bg[j] = [c if c is BG else lerp(BG, c, k) for c in self.bg[j]]

    def changes(self):
        out = []
        for y, now in enumerate(zip(self.ch, self.fg, self.bg, self.bd)):
            if now == self.old[y]:
                continue
            old = self.old[y]
            self.old[y] = now
            lo = 0
            hi = self.w - 1
            if old:
                lo, hi = hi, 0
                for p, q in zip(now, old):
                    if p != q:
                        i = 0
                        j = self.w - 1
                        while p[i] == q[i]:
                            i += 1
                        while p[j] == q[j]:
                            j -= 1
                        lo = min(lo, i)
                        hi = max(hi, j)
            ch, fg, bg, bd = (v[lo : hi + 1] for v in now)
            o = []
            f = b = None
            d = False
            for c, cf, cb, cd in zip(ch, fg, bg, bd):
                if c == " ":
                    cf, cd = f, d
                if cd != d:
                    o.append("\x1b[1m" if cd else "\x1b[22m")
                    d = cd
                if cf != f:
                    o.append("\x1b[38;2;%d;%d;%dm" % cf)
                    f = cf
                if cb != b:
                    o.append("\x1b[48;2;%d;%d;%dm" % cb)
                    b = cb
                o.append(c)
            out.append((y, lo, "".join(o) + "\x1b[0m"))
        return out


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
    """A soft glow below a line: the closer to the line, the brighter."""
    if len(pts) < 2:
        return
    j = 0
    for i in range(w):
        q = x0 + (x1 - x0) * (i + 0.5) / w
        while j < len(pts) - 2 and pts[j + 1][0] < q:
            j += 1
        (ax, ay), (bx, by) = pts[j], pts[j + 1]
        if ay is None or by is None or q < ax or q > bx:
            continue
        v = ay + (by - ay) * (q - ax) / ((bx - ax) or 1)
        r = (hi - v) / (hi - lo) * h
        for yy in range(max(0, int(r)), h):
            c.bg[y + yy][x + i] = lerp(
                c.bg[y + yy][x + i],
                col,
                k * min(1, yy + 1 - r) * min(1, max(0, 1 - (yy - r) / (h - r + 0.5))) ** 1.6,
            )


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
    """Cells side by side in a sharp case, `h` rows high with `foot` free rows for text at the bottom; the cap sticks out
    one row above. Returns the width.
    cells: (how full, what will stay inside, colour), 0..1, each a column `tw` wide. Bright is what it will still give,
    dim is what stays inside. Edges are exact to an eighth of a row.
    way: 1 charging, -1 giving, 0 at rest; beat: the step of the light that runs along with the current.
    """
    W = len(cells) * (tw + 1) + 3
    N = h - 2 - foot
    cap = W // 4
    cap += (W - cap) % 2
    mid = x + (W - cap) // 2
    c.put(x, y, "┏" + "━" * (W - 2) + "┓", wall)
    c.put(x, y + h - 1, "┗" + "━" * (W - 2) + "┛", wall)
    c.put(mid, y - 1, "▄" * cap, wall)
    c.put(mid, y, "▀" * cap, wall)
    for j in range(1, h - 1):
        c.put(x, y + j, "┃", wall)
        c.put(x + W - 1, y + j, "┃", wall)
    head = beat % (N + 5) if way > 0 else N + 4 - beat % (N + 5)
    for n, (v, low, col) in enumerate(cells):
        q = x + 2 + n * (tw + 1)
        top = max(1, min(N * 8, round(v * N * 8)))
        cut = min(top, round(low * N * 8))
        slot = lerp(BG, col, 0.09)
        for r in range(N):
            t = min(8, max(0, top - r * 8))
            k = min(t, max(0, cut - r * 8))
            lit = {0: 1, 1: 0.55, 2: 0.2}.get((head - r) * way, 0) if way else 0
            hot = lerp(col, WHITE, 0.5 * lit)
            cold = lerp(BG, col, 0.42 + 0.3 * lit)
            seg = 7 + (r == N - 1)  # a thin line between the segments, none above the last one
            if not t:
                f, b, ch = slot, BG, seg  # an empty segment
            elif k == t:
                f, b, ch = (cold, BG, seg) if t == 8 else (cold, slot, t)
            elif not k or k <= 8 - t:
                # three colours do not fit into one row: the nearer edge gives way
                f, b, ch = (hot, BG, seg) if t == 8 else (hot, slot, t)
            else:
                f, b, ch = cold, hot, k
            c.put(q, y + N - r, chr(0x2580 + ch) * tw, f, b)
        r = (top + 7) // 8
        text = f"{v * 100:.0f} %"
        inside = r >= N  # the number stands on the level, or in it when there is no room above
        if inside:
            r = N - 2
            solid = cut <= r * 8
            c.center(
                y + N - r,
                text,
                BG if solid else WHITE,
                q,
                tw,
                bold=True,
                bg=col if solid else lerp(BG, col, 0.42),
            )
        else:
            c.put(q, y + N - r, " " * tw, slot, slot)
            c.center(y + N - r, text, WHITE, q, tw, bold=True, bg=slot)
    return W


def stars(c, t, y0, y1, seed=7, n=70):
    """A quiet sky in the empty places, two columns away from anything drawn."""
    for i in range(n):
        q = math.sin(i * 127.1 + seed) * 43758.5453
        r = math.sin(i * 311.7 + seed) * 24634.6345
        sx = q - math.floor(q)
        sy = r - math.floor(r)
        x = int(((sx - t * (0.0012 + i % 5 * 0.0009)) % 1) * c.w) % c.w
        y = y0 + int(sy * (y1 - y0))
        if not 0 <= y < c.h:
            continue
        ch = c.ch[y]
        bg = c.bg[y]
        if all(ch[k] == " " and bg[k] is BG for k in range(max(0, x - 2), min(c.w, x + 3))):
            c.put(
                x,
                y,
                "·" if i % 7 else "✦",
                lerp(BG, ARCH(sx), (0.16 if i % 7 else 0.24) * (0.55 + 0.45 * math.sin(t * 1.3 + i))),
            )


def aurora(c, t, k=1.0, rows=8):
    """A soft light that breathes along the bottom edge, behind everything else."""
    for x in range(c.w):
        top = (
            rows
            * 2
            * (
                0.30
                + 0.42 * (0.5 + 0.5 * math.sin(x * 0.045 + t * 0.33))
                + 0.28 * (0.5 + 0.5 * math.sin(x * 0.021 - t * 0.21 + 2))
            )
        )
        col = ARCH(x / c.w * 0.8 + t * 0.02)
        side = min(1, (x + 1) / 12, (c.w - x) / 12)
        tint = [
            (
                lerp(BG, col, 0.24 * k * side * min(1, (j + 1) / 5) * (1 - (j + 0.5) / top) ** 1.4)
                if j < top - 0.5
                else BG
            )
            for j in range(rows * 2)
        ]  # fades towards the edges too
        for r in range(rows):
            y = c.h - 1 - r
            low, high = tint[r * 2], tint[r * 2 + 1]
            if y < 0 or c.bg[y][x] is not BG or low is BG and high is BG:
                continue
            if c.ch[y][x] == " ":
                c.ch[y][x] = "▀"
                c.fg[y][x] = high
                c.bd[y][x] = False
            c.bg[y][x] = low
