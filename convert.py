import json, lzma, subprocess, sys, argparse
import numpy as np
from PIL import Image, ImageDraw, ImageFont

RAMP_CHARS = " .'`,:;-~=+*ox%#&8@$"
FONTS = ["/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf", "/System/Library/Fonts/Menlo.ttc", "/System/Library/Fonts/Monaco.ttf", "C:/Windows/Fonts/consola.ttf"]

def build_ramp():
    f = None
    for p in FONTS:
        try:
            f = ImageFont.truetype(p, 48)
            break
        except OSError:
            pass
    f = f or ImageFont.load_default(size=48)
    cov = []
    for ch in RAMP_CHARS:
        im = Image.new("L", (30, 60), 0)
        ImageDraw.Draw(im).text((0, 0), ch, fill=255, font=f)
        cov.append(np.asarray(im, np.float32).mean())
    cov = np.array(cov)
    order = np.argsort(cov, kind="stable")
    chars = "".join(RAMP_CHARS[i] for i in order)
    c = cov[order]
    return chars, (c - c.min()) / (c.max() - c.min())

def read_frames(path, w, h):
    p = subprocess.Popen(["ffmpeg", "-v", "error", "-i", path, "-vf", f"scale={w}:{h}:flags=lanczos", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE)
    n = w * h * 3
    while True:
        b = p.stdout.read(n)
        if len(b) < n:
            break
        yield np.frombuffer(b, np.uint8).reshape(h, w, 3).astype(np.float32) / 255.0
    p.wait()

def convert(path, cols, aspect, sx=4, sy=8):
    rows = int(round(cols / aspect / 2))
    chars, cov = build_ramp()
    lut = np.zeros(256, np.uint8)
    for i in range(256):
        lut[i] = min(len(chars) - 1, int(i / 256 * len(chars)))
    edge_chars = "-/|\\"
    out_chars = chars + edge_chars
    ei = len(chars)
    prev_c = prev_rgb = eq = None
    frames = []
    for img in read_frames(path, cols * sx, rows * sy):
        blk = img.reshape(rows, sy, cols, sx, 3).mean(axis=(1, 3))
        lum = blk @ np.array([0.2126, 0.7152, 0.0722], np.float32)
        if eq is None:
            eq = np.sort(lum.ravel())
        rank = np.searchsorted(eq, lum.ravel()).reshape(lum.shape) / eq.size
        lo, hi = np.percentile(lum, 1), np.percentile(lum, 99.5)
        lin = np.clip((lum - lo) / max(hi - lo, 1e-3), 0, 1)
        l = np.clip(0.55 * rank + 0.45 * lin, 0, 1)
        g = img @ np.array([0.2126, 0.7152, 0.0722], np.float32)
        gs = g.reshape(rows, sy, cols, sx).mean(axis=(1, 3))
        gx = np.zeros_like(gs); gy = np.zeros_like(gs)
        gx[:, 1:-1] = gs[:, 2:] - gs[:, :-2]
        gy[1:-1, :] = (gs[2:, :] - gs[:-2, :]) * 0.5
        mag = np.hypot(gx, gy)
        ang = (np.degrees(np.arctan2(gy, gx)) + 180) % 180
        k = np.array([1, 4, 6, 4, 1], np.float32) / 16
        bl = lum.copy()
        for _ in range(3):
            bl = np.apply_along_axis(lambda v: np.convolve(np.pad(v, 2, mode="edge"), k, "valid"), 1, bl)
            bl = np.apply_along_axis(lambda v: np.convolve(np.pad(v, 2, mode="edge"), k, "valid"), 0, bl)
        det = np.clip(0.5 + (lum - bl) * 2.5, 0, 1)
        m = lum.copy()
        for _ in range(int(cols / 25)):
            m = np.apply_along_axis(lambda v: np.convolve(np.pad(v, 2, mode="edge"), k, "valid"), 1, m)
            m = np.apply_along_axis(lambda v: np.convolve(np.pad(v, 2, mode="edge"), k, "valid"), 0, m)
        v = (lum - m) ** 2
        for _ in range(int(cols / 25)):
            v = np.apply_along_axis(lambda x: np.convolve(np.pad(x, 2, mode="edge"), k, "valid"), 1, v)
            v = np.apply_along_axis(lambda x: np.convolve(np.pad(x, 2, mode="edge"), k, "valid"), 0, v)
        loc = 1 / (1 + np.exp(-(lum - m) / (np.sqrt(v) + 0.04) * 1.6))
        dens = np.clip(0.1 + 0.45 * l + 0.45 * loc + 0.35 * (det - 0.5), 0, 1)
        ci = lut[(dens * 255).astype(np.uint8)].astype(np.uint8)
        thr = np.percentile(mag, 96)
        edge = (mag > max(thr, 0.08)) & (dens > 0.2)
        d = ((ang + 22.5) // 45).astype(int) % 4
        emap = np.array([2, 1, 0, 3])
        ci = np.where(edge, ei + emap[d], ci).astype(np.uint8)
        mx = blk.max(axis=2, keepdims=True)
        hue = blk / np.maximum(mx, 1e-3)
        sat = hue.mean(axis=2, keepdims=True)
        hue = np.clip(sat + (hue - sat) * 1.25, 0, 1)
        col = hue * np.clip(np.clip(mx, 0, 1) ** 0.85 * 1.08, 0, 1)
        rgb = (col * 255).astype(np.int16)
        if prev_c is not None:
            same = (np.abs(rgb - prev_rgb).max(axis=2) < 14)
            rgb = np.where(same[..., None], prev_rgb, rgb)
            near = (ci < ei) & (prev_c < ei) & (np.abs(ci.astype(int) - prev_c.astype(int)) <= 1)
            ci = np.where(near, prev_c, ci)
        prev_c, prev_rgb = ci, rgb
        frames.append(np.concatenate([ci[..., None], rgb.astype(np.uint8)], axis=2))
    return out_chars, cols, rows, frames

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("video"); ap.add_argument("out")
    ap.add_argument("--widths", default="160,240,320")
    ap.add_argument("--fps", type=float, default=30)
    a = ap.parse_args()
    probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "csv=p=0", a.video], capture_output=True, text=True).stdout.strip().split(",")
    aspect = int(probe[0]) / int(probe[1])
    sizes = []
    blobs = []
    for w in map(int, a.widths.split(",")):
        chars, cols, rows, frames = convert(a.video, w, aspect)
        blobs.append(np.stack(frames).tobytes())
        sizes.append({"cols": cols, "rows": rows, "frames": len(frames)})
        print(w, rows, len(frames), file=sys.stderr)
    head = json.dumps({"chars": chars, "fps": a.fps, "sizes": sizes}).encode()
    with lzma.open(a.out, "wb", preset=9 | lzma.PRESET_EXTREME) as f:
        f.write(len(head).to_bytes(4, "big") + head)
        for b in blobs:
            f.write(b)
