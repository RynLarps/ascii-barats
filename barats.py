import argparse, json, lzma, os, shutil, signal, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))

def load(path):
    with lzma.open(path, "rb") as f:
        data = f.read()
    n = int.from_bytes(data[:4], "big")
    meta = json.loads(data[4:4 + n])
    off = 4 + n
    out = []
    for s in meta["sizes"]:
        sz = s["frames"] * s["rows"] * s["cols"] * 4
        out.append((s, memoryview(data)[off:off + sz]))
        off += sz
    return meta, out

def layout(sizes, tc, tr, fit):
    def scale(s):
        f = min if fit else max
        return f(tc / s["cols"], tr / s["rows"])
    ok = [x for x in sizes if scale(x[0]) <= 1.0001]
    info, buf = min(ok, key=lambda x: x[0]["cols"]) if ok else max(sizes, key=lambda x: x[0]["cols"])
    k = scale(info)
    oc = min(tc, int(info["cols"] * k)) if fit else tc
    orow = min(tr, int(info["rows"] * k)) if fit else tr
    cx = (info["cols"] - oc / k) / 2
    cy = (info["rows"] - orow / k) / 2
    xs = [min(info["cols"] - 1, max(0, int(cx + (j + 0.5) / k))) for j in range(oc)]
    ys = [min(info["rows"] - 1, max(0, int(cy + (i + 0.5) / k))) for i in range(orow)]
    return info, buf, xs, ys

def c256(r, g, b):
    if abs(r - g) < 10 and abs(g - b) < 10:
        v = (r + g + b) // 3
        if v < 8:
            return 16
        if v > 238:
            return 231
        return 232 + (v - 8) // 10
    q = lambda x: 0 if x < 48 else 1 if x < 115 else (x - 35) // 40
    return 16 + 36 * q(r) + 6 * q(g) + q(b)

def make_sgr(style, truecolor):
    cache = {}
    def sgr(key):
        s = cache.get(key)
        if s is None:
            r, g, b = key
            if style == "tint":
                f = (min(255, int(r * 1.15 + 40)), min(255, int(g * 1.15 + 40)), min(255, int(b * 1.15 + 40)))
                k = (int(r * 0.6), int(g * 0.6), int(b * 0.6))
            else:
                f = (min(255, int(r * 1.45 + 35)), min(255, int(g * 1.45 + 35)), min(255, int(b * 1.45 + 35)))
                k = None
            if truecolor:
                s = f"\x1b[38;2;{f[0]};{f[1]};{f[2]}" + (f";48;2;{k[0]};{k[1]};{k[2]}m" if k else "m")
            else:
                s = f"\x1b[38;5;{c256(*f)}" + (f";48;5;{c256(*k)}m" if k else "m")
            cache[key] = s
        return s
    return sgr

def encode(meta, info, buf, xs, ys, x0, y0, style, truecolor, bar, thr=45):
    C, F = info["cols"], info["frames"]
    chars = meta["chars"]
    flen = info["rows"] * C * 4
    sgr = make_sgr(style, truecolor)
    offs = [x * 4 for x in xs]
    nr, nc = len(ys), len(xs)
    shown = [[None] * nc for _ in range(nr)]
    ne = len(chars) - 4
    if style == "ascii":
        chars = "".join(chars[min(ne - 1, round(8 + i * (ne - 9) / (ne - 1)))] for i in range(ne)) + chars[ne:]
    out = []
    def pass_(fi, first):
        base = (fi % F) * flen
        parts = []
        last = None
        for r, y in enumerate(ys):
            row = bytes(buf[base + y * C * 4: base + (y + 1) * C * 4])
            srow = shown[r]
            pos = -1
            for c, o in enumerate(offs):
                ch, rr, gg, bb = row[o], row[o + 1], row[o + 2], row[o + 3]
                cur = srow[c]
                if cur is not None and (cur[0] == ch or (ch < ne and cur[0] < ne and abs(cur[0] - ch) <= 1)) and abs(cur[1] - rr) + abs(cur[2] - gg) + abs(cur[3] - bb) < thr:
                    continue
                key = (rr & 0xF8, gg & 0xF8, bb & 0xF8)
                srow[c] = (ch, rr, gg, bb)
                if pos != c:
                    parts.append(f"\x1b[{y0 + r};{x0 + c}H")
                code = sgr(key)
                if code != last:
                    parts.append(code)
                    last = code
                parts.append(chars[ch])
                pos = c + 1
        return ("\x1b[?2026h" + "".join(parts) + "\x1b[?2026l").encode()
    out.append(pass_(0, True))
    for fi in range(1, F + 1):
        out.append(pass_(fi, False))
        if bar and fi % 6 == 0:
            sys.stdout.write(f"\r  loading {int(100 * fi / F):3d}%")
            sys.stdout.flush()
    return out

def ghostty(*actions):
    if os.environ.get("TERM_PROGRAM", "").lower() != "ghostty" or sys.platform != "darwin":
        return False
    script = "\n".join(f'perform action "{a}" on focused terminal of selected tab of front window' for a in actions)
    import subprocess
    try:
        r = subprocess.run(["osascript", "-e", f'tell application "Ghostty"\n{script}\nend tell'], capture_output=True, timeout=5)
        return r.returncode == 0
    except Exception:
        return False

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("file", nargs="?", default=os.path.join(HERE, "barats.ascv"))
    ap.add_argument("--style", choices=["tint", "ascii"], default="tint")
    ap.add_argument("--fit", action="store_true")
    ap.add_argument("--fps", type=float)
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--colors", choices=["auto", "true", "256"], default="auto")
    ap.add_argument("--wait", type=float, default=0)
    ap.add_argument("--no-fullscreen", action="store_true")
    a = ap.parse_args()
    meta, sizes = load(a.file)
    tcol = a.colors == "true" or (a.colors == "auto" and os.environ.get("TERM_PROGRAM") != "Apple_Terminal")
    def build(bar):
        tc, tr = shutil.get_terminal_size((120, 40))
        info, buf, xs, ys = layout(sizes, tc, tr, a.fit)
        x0 = (tc - len(xs)) // 2 + 1
        y0 = (tr - len(ys)) // 2 + 1
        return (tc, tr), info, encode(meta, info, buf, xs, ys, x0, y0, a.style, tcol, bar)
    fs = not a.no_fullscreen and ghostty("toggle_fullscreen", "decrease_font_size:3")
    if fs:
        time.sleep(1.0)
    if a.wait:
        time.sleep(a.wait)
    size, info, frames = build(True)
    resized = [False]
    if hasattr(signal, "SIGWINCH"):
        signal.signal(signal.SIGWINCH, lambda *_: resized.__setitem__(0, True))
    fps = a.fps or meta["fps"]
    out = sys.stdout.buffer
    def restore(*_):
        out.write(b"\x1b[0m\x1b[2J\x1b[?25h\x1b[?1049l")
        out.flush()
        if fs:
            ghostty("reset_font_size", "toggle_fullscreen")
        if os.environ.get("TERM_PROGRAM") == "vscode":
            print('tip: looks washed out in vs code? set "terminal.integrated.minimumContrastRatio": 1 in settings')
        sys.exit(0)
    signal.signal(signal.SIGINT, restore)
    signal.signal(signal.SIGTERM, restore)
    out.write(b"\x1b[?1049h\x1b[?25l\x1b[48;2;0;0;0m\x1b[2J")
    out.write(frames[0])
    out.flush()
    dt = 1 / fps
    t = time.perf_counter()
    i = 1
    F = info["frames"]
    try:
        while True:
            if i % 15 == 0 and shutil.get_terminal_size((120, 40)) != size:
                resized[0] = True
            if resized[0]:
                resized[0] = False
                time.sleep(0.3)
                if shutil.get_terminal_size((120, 40)) != size:
                    out.write(b"\x1b[0m\x1b[48;2;0;0;0m\x1b[2J")
                    out.flush()
                    size, info, frames = build(False)
                    F = info["frames"]
                    out.write(b"\x1b[48;2;0;0;0m\x1b[2J" + frames[0])
                    out.flush()
                    i = 1
                    t = time.perf_counter()
                    continue
            t += dt
            out.write(frames[i])
            out.flush()
            i += 1
            if i > F:
                if a.once:
                    break
                i = 1
            d = t - time.perf_counter()
            if d > 0:
                time.sleep(d)
            elif d < -0.25:
                t = time.perf_counter()
    finally:
        restore()

if __name__ == "__main__":
    main()
