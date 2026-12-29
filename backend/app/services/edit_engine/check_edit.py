"""Quality gate for the edit engine.

  python check_edit.py in.mp4 out.mp4 [--sheet sheet.jpg] [--extra 2.6]   check a render, make a contact sheet
  python check_edit.py --moves in.mp4 [--sheet moves.jpg]                 run every move on one frame
--extra: seconds the output is allowed to be longer (kinetic.py end card).
Exit code 0 = passed. A pass does not mean it looks good: open the sheet and look.
"""
import argparse, json, os, subprocess, sys
import cv2, numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
_WIN_FLAGS = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if sys.platform == "win32" else {}


def probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height",
                          "-of", "json", path], stdin=subprocess.DEVNULL, capture_output=True, text=True, check=True, **_WIN_FLAGS).stdout
    d = json.loads(out)
    v = next(s for s in d["streams"] if s["codec_type"] == "video")
    return float(d["format"]["duration"]), v["width"], v["height"], any(s["codec_type"] == "audio" for s in d["streams"])


def grab(path, t):
    c = cv2.VideoCapture(path)
    c.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
    ok, f = c.read()
    c.release()
    return f if ok else None


def sheet(tiles, path, cols=8):
    while len(tiles) % cols:
        tiles.append(np.zeros_like(tiles[0]))
    cv2.imwrite(path, np.vstack([np.hstack(tiles[i:i + cols]) for i in range(0, len(tiles), cols)]))
    print("contact sheet:", path)


def tile(f, label):
    t = cv2.resize(f, (270, 480))
    cv2.rectangle(t, (0, 452), (270, 480), (0, 0, 0), -1)
    cv2.putText(t, label, (6, 473), 0, .6, (255, 255, 255), 1, cv2.LINE_AA)
    return t


def check_render(src, out, path, extra):
    if not os.path.isfile(out) or not os.path.getsize(out):
        return ["no output file"]
    d0, w0, h0, a0 = probe(src)
    d1, w1, h1, a1 = probe(out)
    bad = []
    if not d0 - .2 <= d1 <= d0 + extra + .2:
        bad.append(f"duration {d1:.2f}s, input {d0:.2f}s")
    if abs(w1 / h1 - w0 / h0) > .01:
        bad.append(f"shape changed: {w0}x{h0} -> {w1}x{h1}")
    if a0 and not a1:
        bad.append("audio was lost")
    tiles, changed = [], []
    for t in np.arange(.4, min(d0, d1) - .3, .5):
        a, b = grab(src, t), grab(out, t)
        if a is None or b is None:
            continue
        a = cv2.resize(a, (b.shape[1], b.shape[0]))
        changed.append(float(np.abs(a.astype(int) - b).mean()))
        if b.mean() < 6 and a.mean() > 30:
            bad.append(f"black frame at {t:.1f}s")
        tiles.append(tile(b, f"{t:.1f}s"))
    if not tiles:
        return bad + ["could not read frames"]
    if np.mean([c > 12 for c in changed]) < .15:
        bad.append("almost no visible editing (fewer than 15% of samples differ clearly from the input)")
    sheet(tiles, path)
    return bad


def check_moves(src, path):
    sys.path.insert(0, HERE)
    import moves
    from matte import matte
    from faces import face
    f = grab(src, 1.0)
    if f is None:
        return ["could not read the input"]
    H, W = f.shape[:2]
    m = np.clip((cv2.resize(matte(f) / 255, (W, H)) - .35) / .35, 0, 1).astype(np.float32)[..., None]
    found = face(f)
    bad, tiles = [], []
    for name in moves.LOOKS:
        e = {"type": name, "start": 0.0, "end": 2.0, "label": "NAME", "text": "NAME",
             "face": found["box"] if found else [.35, .15, .65, .35]}
        try:
            for t in (0.0, .1, .7, 1.99):
                o = moves.apply(f.copy(), m.copy(), e, t)
                if o.shape != f.shape or o.dtype != np.uint8:
                    raise ValueError(f"returned {o.shape} {o.dtype}")
                if t == .7:
                    tiles.append(tile(o, name))
        except Exception as exc:
            bad.append(f"{name}: {exc}")
    for name in moves.TIME:
        idx = [moves.source_index([{"type": name, "start": 1.0, "end": 2.4}], i, 30) for i in range(30, 72)]
        if min(idx) < 30 or max(idx) > 72:
            bad.append(f"{name}: leaves its time window")
    if tiles:
        sheet(tiles, path, cols=6)
    return bad


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("src"); ap.add_argument("out", nargs="?"); ap.add_argument("--moves", action="store_true")
    ap.add_argument("--sheet", default="sheet.jpg"); ap.add_argument("--extra", type=float, default=0.0)
    a = ap.parse_args()
    if not a.moves and not a.out:
        ap.error("give the output video, or use --moves")
    problems = check_moves(a.src, a.sheet) if a.moves else check_render(a.src, a.out, a.sheet, a.extra)
    print("FAIL:\n - " + "\n - ".join(problems) if problems else "PASS")
    sys.exit(1 if problems else 0)
