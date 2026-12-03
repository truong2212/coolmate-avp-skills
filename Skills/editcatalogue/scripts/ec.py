#!/usr/bin/env python3
"""ec.py — harness dựng video catalogue Coolmate (skill: editcatalogue).

Mọi lệnh chạy theo 1 "batch root" = folder chứa các folder SP (mỗi folder SP chứa các .MP4).
Dữ liệu làm việc lưu trong <root>/_editcatalogue/_work/ nên chạy tiếp được giữa các phiên.
Các bước nặng đều idempotent + có time budget: gọi lặp lại cùng lệnh cho tới khi báo DONE.

Lệnh:
  init       quét footage -> manifest.json
  keyframes  trích keyframe (nhanh) cho mọi clip
  sheets     contact sheet keyframe theo từng folder SP -> _review/<sp>_sheetN.jpg
  analyze    phân tích 30fps các cửa sổ: thumbnail 0.27s + chuyển động máy
  summary    bảng chuyển động máy (pan/tilt/zoom/tĩnh + jitter) theo cửa sổ 1s
  activity   mức chuyển động của mẫu (clip tripod) + gợi ý đoạn xoay
  strip      ghép thumbnail 0.27s của các cửa sổ -> _review/<name>.jpg
  render     render từng đoạn theo EDL (1080x1920, 60p, 40Mbps)
  assemble   nối các đoạn -> _editcatalogue/<name>_catalogue_1080x1920_60p<suffix>.mp4
  qc         kiểm tra thông số + contact sheet QC + timeline .md
  status     tình trạng các bước

Ví dụ:
  python3 ec.py --root "$HOME/mnt/TEST CATALOGUE" init
  python3 ec.py --root ... keyframes            # lặp tới khi DONE
  python3 ec.py --root ... sheets
  python3 ec.py --root ... analyze "Video 1/C0373:0-7,20-34,38-45.5" "Video 1/C0381"
  python3 ec.py --root ... activity C0373 20 34
  python3 ec.py --root ... strip v1_detail C0381:0:5 C0379:0:7
  python3 ec.py --root ... render edl/tee_den_do.json   # lặp tới khi DONE
  python3 ec.py --root ... assemble edl/tee_den_do.json --suffix _v1
  python3 ec.py --root ... qc edl/tee_den_do.json --suffix _v1
"""
import argparse, glob, json, os, shutil, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ec_color
import ec_auto
from types import SimpleNamespace

T0 = time.time()
OUT_W, OUT_H, OUT_FPS = 1080, 1920, 60
ENC = ["-c:v", "libx264", "-profile:v", "high", "-preset", "medium", "-b:v", "40M",
       "-maxrate", "44M", "-bufsize", "80M", "-g", "60", "-pix_fmt", "yuv420p"]
FONT_CANDIDATES = ["/usr/share/fonts/truetype/lato/Lato-Bold.ttf",
                   "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                   "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
                   "/Library/Fonts/Arial.ttf"]


# ---------------------------------------------------------------- helpers
def P(*a):
    print(*a, flush=True)

def font(size):
    from PIL import ImageFont
    for f in FONT_CANDIDATES:
        if os.path.exists(f):
            return ImageFont.truetype(f, size)
    return ImageFont.load_default()

def ffprobe_json(path):
    out = subprocess.check_output(["ffprobe", "-v", "error", "-print_format", "json",
                                   "-show_streams", "-show_format", path])
    return json.loads(out)

class Ctx:
    def __init__(self, root):
        self.root = os.path.abspath(os.path.expanduser(root))
        self.out = os.path.join(self.root, "_editcatalogue")
        self.work = os.path.join(self.out, "_work")
        self.review = os.path.join(self.out, "_review")
        for d in (self.out, self.work, self.review):
            os.makedirs(d, exist_ok=True)
        self.mf_path = os.path.join(self.work, "manifest.json")

    def manifest(self):
        if not os.path.exists(self.mf_path):
            sys.exit("Chưa có manifest. Chạy: ec.py init")
        return json.load(open(self.mf_path))

    def clip(self, key):
        """key: 'C0373' | '20251230_C0373' | 'Video 1/C0373'"""
        mf = self.manifest()
        folder = None
        if "/" in key:
            folder, key = key.rsplit("/", 1)
        hits = [c for c in mf["clips"] if key in c["name"] and (folder is None or c["folder"] == folder)]
        if not hits:
            sys.exit(f"Không thấy clip {key}")
        if len(hits) > 1:
            sys.exit(f"Clip {key} trùng nhiều folder, ghi rõ 'Folder/{key}'")
        return hits[0]


def run_budget(jobs, fn, workers, budget, est):
    """Chạy jobs song song; không khởi động job mới nếu thời gian còn lại < est.
    Trả về số job còn lại (0 = DONE)."""
    pending = [j for j in jobs if not j["done"]()]
    started = []

    def wrap(j):
        if time.time() - T0 + est > budget:
            return False
        fn(j)
        return True

    with ThreadPoolExecutor(workers) as ex:
        res = list(ex.map(wrap, pending))
    left = sum(1 for j in pending if not j["done"]())
    return left


def clean_tmp(d):
    for f in glob.glob(os.path.join(d, "**", "*.tmp*"), recursive=True):
        try:
            if os.path.isdir(f):
                shutil.rmtree(f)
            else:
                os.remove(f)
        except OSError:
            pass


# ---------------------------------------------------------------- init
def cmd_init(c, a):
    clips = []
    for folder in sorted(os.listdir(c.root)):
        fp = os.path.join(c.root, folder)
        if not os.path.isdir(fp) or folder.startswith(("_", ".")) or "ref" in folder.lower():
            continue
        vids = sorted(f for f in os.listdir(fp) if f.lower().endswith((".mp4", ".mov", ".mxf")))
        for v in vids:
            meta = ffprobe_json(os.path.join(fp, v))
            vs = [s for s in meta["streams"] if s.get("codec_type") == "video"][0]
            num, den = vs["r_frame_rate"].split("/")
            rot = int(vs.get("tags", {}).get("rotate", 0) or 0)
            for sd in vs.get("side_data_list", []) or []:
                if "rotation" in sd:
                    rot = int(sd["rotation"]) % 360
            w, h = vs["width"], vs["height"]
            if rot in (90, 270, -90):
                w, h = h, w
            clips.append(dict(folder=folder, file=v, name=os.path.splitext(v)[0],
                              dur=float(meta["format"]["duration"]), fps=int(num) / int(den),
                              w=w, h=h, codec=vs["codec_name"], pix=vs.get("pix_fmt")))
    json.dump(dict(root=c.root, clips=clips), open(c.mf_path, "w"), indent=1, ensure_ascii=False)
    folders = sorted(set(x["folder"] for x in clips))
    P(f"{len(clips)} clip / {len(folders)} folder SP, tổng {sum(x['dur'] for x in clips):.0f}s footage")
    for f in folders:
        cs = [x for x in clips if x["folder"] == f]
        P(f"  {f}: {len(cs)} clip, {sum(x['dur'] for x in cs):.0f}s")
    x = clips[0]
    P(f"Mẫu: {x['w']}x{x['h']} {x['fps']:.3f}fps {x['codec']} {x['pix']}")
    if any(cl["fps"] < 59 for cl in clips):
        P("CẢNH BÁO: có clip < 60fps — xuất 60p chỉ là nhân frame, hỏi anh Trường trước.")
    if any(cl["w"] > cl["h"] for cl in clips):
        P("CẢNH BÁO: có clip ngang — cần crop 9:16 theo vị trí mẫu (render hiện chỉ scale).")


# ---------------------------------------------------------------- keyframes
def cmd_keyframes(c, a):
    mf = c.manifest()
    kd = os.path.join(c.work, "kf")
    os.makedirs(kd, exist_ok=True)
    clean_tmp(kd)
    jobs = []
    for cl in mf["clips"]:
        done = os.path.join(kd, cl["name"] + ".done")
        def fn(j, cl=cl, done=done):
            od = os.path.join(kd, cl["name"])
            os.makedirs(od, exist_ok=True)
            r = subprocess.run(["ffmpeg", "-v", "error", "-threads", "1", "-skip_frame", "nokey",
                                "-i", os.path.join(c.root, cl["folder"], cl["file"]), "-an",
                                "-vsync", "0", "-vf", "scale=270:480:flags=bilinear", "-q:v", "4",
                                "-frame_pts", "1", os.path.join(od, "%08d.jpg")])
            if r.returncode == 0:
                open(done, "w").write(str(cl["fps"]))
        jobs.append(dict(fn=fn, done=lambda d=done: os.path.exists(d)))
    left = run_budget(jobs, lambda j: j["fn"](j), a.jobs, a.budget, 20)
    P("DONE" if left == 0 else f"CÒN {left} clip — chạy lại lệnh")


def cmd_sheets(c, a):
    from PIL import Image, ImageDraw
    mf = c.manifest()
    kd = os.path.join(c.work, "kf")
    f20 = font(20)
    TW, TH, COLS, ROWS = 160, 284, 9, 7
    for folder in sorted(set(x["folder"] for x in mf["clips"])):
        tiles = []
        for cl in [x for x in mf["clips"] if x["folder"] == folder]:
            fr = sorted(glob.glob(os.path.join(kd, cl["name"], "*.jpg")))
            step = 2 if len(fr) > 12 else 1
            for p in fr[::step]:
                t = int(os.path.basename(p)[:-4]) / cl["fps"]
                tiles.append((p, f"{cl['name'].split('_')[-1]} {t:.0f}s"))
        tag = folder.replace(" ", "_")
        for f in glob.glob(os.path.join(c.review, f"kf_{tag}_*.jpg")):
            os.remove(f)
        per = COLS * ROWS
        for si in range(0, len(tiles), per):
            chunk = tiles[si:si + per]
            rows = (len(chunk) + COLS - 1) // COLS
            im = Image.new("RGB", (COLS * TW, rows * TH), "black")
            d = ImageDraw.Draw(im)
            for k, (p, lab) in enumerate(chunk):
                x, y = (k % COLS) * TW, (k // COLS) * TH
                im.paste(Image.open(p).resize((TW, TH)), (x, y))
                d.rectangle([x, y, x + TW, y + 24], fill=(0, 0, 0))
                d.text((x + 3, y + 1), lab, fill=(255, 60, 60), font=f20)
            out = os.path.join(c.review, f"kf_{tag}_{si // per + 1}.jpg")
            im.save(out, quality=82)
            P(out)


# ---------------------------------------------------------------- analyze
def parse_targets(c, targets):
    """'Video 1/C0373:0-7,20-34' hoặc 'C0381' (cả clip) -> list (clip, start, dur) chia ≤6s"""
    out = []
    for t in targets:
        key, _, rng = t.partition(":")
        cl = c.clip(key)
        wins = []
        if rng:
            for r in rng.split(","):
                s, e = r.split("-")
                wins.append((float(s), min(float(e), cl["dur"])))
        else:
            wins = [(0.0, cl["dur"])]
        for s, e in wins:
            x = s
            while x < e - 0.05:
                d = min(6.0, e - x)
                out.append((cl, round(x, 2), round(d, 2)))
                x += 6.0
    return out


def analyze_one(c, cl, start, dur):
    import numpy as np, cv2
    tag = f"{cl['name'].split('_')[-1]}_{start:06.2f}"
    od = os.path.join(c.work, "an", tag)
    if os.path.exists(os.path.join(od, "done")):
        return
    tmp = od + ".tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    W, H = 144, 256
    cmd = ["ffmpeg", "-v", "error", "-threads", "1", "-ss", str(start), "-t", str(dur),
           "-i", os.path.join(c.root, cl["folder"], cl["file"]), "-an",
           "-vf", f"fps=30,scale={W}:{H}:flags=bilinear,format=gray", "-f", "rawvideo", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE)
    prev = None; i = 0; rows = []
    while True:
        buf = p.stdout.read(W * H)
        if len(buf) < W * H:
            break
        g = np.frombuffer(buf, np.uint8).reshape(H, W)
        t = start + i / 30
        if i % 8 == 0:
            cv2.imwrite(os.path.join(tmp, f"{t:07.3f}.jpg"), g)
        if prev is not None:
            dx = dy = 0.0; sc = 1.0; n = 0
            pts = cv2.goodFeaturesToTrack(prev, 200, 0.01, 5)
            if pts is not None and len(pts) > 8:
                nxt, st, _ = cv2.calcOpticalFlowPyrLK(prev, g, pts, None)
                good = st.ravel() == 1
                if good.sum() > 8:
                    M, inl = cv2.estimateAffinePartial2D(pts[good], nxt[good], method=cv2.RANSAC,
                                                         ransacReprojThreshold=2)
                    if M is not None:
                        dx, dy = M[0, 2], M[1, 2]
                        sc = float(np.hypot(M[0, 0], M[1, 0])); n = int(inl.sum())
            diff = float(np.abs(g.astype(np.float32) - prev).mean())
            rows.append((t, dx, dy, sc, n, diff))
        prev = g; i += 1
    p.wait()
    np.savetxt(os.path.join(tmp, "motion.csv"), np.array(rows), delimiter=",", fmt="%.4f")
    open(os.path.join(tmp, "done"), "w").close()
    shutil.rmtree(od, ignore_errors=True)
    os.rename(tmp, od)


def cmd_analyze(c, a):
    os.makedirs(os.path.join(c.work, "an"), exist_ok=True)
    clean_tmp(os.path.join(c.work, "an"))
    targets = list(a.targets)
    if a.plan:
        targets += [l.strip() for l in open(a.plan) if l.strip() and not l.startswith("#")]
    jobs = []
    for cl, s, d in parse_targets(c, targets):
        done = os.path.join(c.work, "an", f"{cl['name'].split('_')[-1]}_{s:06.2f}", "done")
        jobs.append(dict(fn=lambda j, cl=cl, s=s, d=d: analyze_one(c, cl, s, d),
                         done=lambda p=done: os.path.exists(p)))
    left = run_budget(jobs, lambda j: j["fn"](j), a.jobs, a.budget, 90)
    P(f"{len(jobs) - left}/{len(jobs)} job xong. " + ("DONE" if left == 0 else "Chạy lại lệnh."))


def load_motion(c, clip):
    import numpy as np
    rows = []
    for d in sorted(glob.glob(os.path.join(c.work, "an", f"{clip}_*"))):
        f = os.path.join(d, "motion.csv")
        if os.path.exists(f) and not d.endswith(".tmp"):
            m = np.loadtxt(f, delimiter=",", ndmin=2)
            if len(m):
                rows.append(m)
    return np.vstack(rows) if rows else None


def cmd_summary(c, a):
    import numpy as np
    for clip in a.clips:
        m = load_motion(c, clip)
        if m is None:
            P(f"== {clip}: chưa analyze"); continue
        line = []
        t = m[0, 0]
        while t + a.win <= m[-1, 0] + 1e-6:
            w = m[(m[:, 0] >= t) & (m[:, 0] < t + a.win)]
            if len(w) > 5:
                dx, dy, ls = w[:, 1], w[:, 2], np.log(w[:, 3]) * 100
                mag = np.array([abs(dx.mean()), abs(dy.mean()), abs(ls.mean()) * 2])
                jit = np.sqrt(np.var(np.diff(dx)) + np.var(np.diff(dy)))
                typ = ["pan", "tilt", "zoom"][mag.argmax()] if mag.max() > 0.35 else "tĩnh"
                if typ == "zoom":
                    typ = "zi" if ls.mean() > 0 else "zo"
                line.append(f"{t:.1f} {typ} m{mag.max():.1f} j{jit:.1f}")
            t += a.step
        P(f"== {clip}: " + " | ".join(line))
    P("Đọc: m = độ lớn chuyển động máy, j = jitter (cao do máy rung HOẶC tay/mẫu chuyển động — xem strip để phân biệt)")


def cmd_activity(c, a):
    """Mức chuyển động của mẫu (diff giữa frame 30fps, làm mượt 0.2s) + gợi ý xoay."""
    import numpy as np
    m = load_motion(c, a.clip)
    if m is None or m.shape[1] < 6:
        sys.exit("Chưa analyze clip này (hoặc dữ liệu cũ thiếu cột diff) — chạy analyze")
    m = m[(m[:, 0] >= a.t0) & (m[:, 0] <= a.t1)]
    t, d = m[:, 0], m[:, 5]
    k = 6
    ds = np.convolve(d, np.ones(k) / k, mode="same")
    thr = a.thr if a.thr else max(np.percentile(ds, 30) * 2.2, 0.6)
    moving = ds > thr
    # gom đoạn
    segs = []
    i = 0
    while i < len(t):
        if moving[i]:
            j = i
            while j < len(t) and moving[j]:
                j += 1
            if t[j - 1] - t[i] >= 0.25:
                segs.append((t[i], t[j - 1]))
            i = j
        else:
            i += 1
    # nối đoạn cách nhau < 0.2s
    merged = []
    for s in segs:
        if merged and s[0] - merged[-1][1] < 0.35:
            merged[-1] = (merged[-1][0], s[1])
        else:
            merged.append(s)
    P(f"== {a.clip} {a.t0}-{a.t1}s  ngưỡng {thr:.2f}")
    P("Biểu đồ (mỗi ký tự 0.1s, █ = đang chuyển động):")
    s = ""
    for x in np.arange(a.t0, a.t1, 0.1):
        w = (t >= x) & (t < x + 0.1)
        s += "█" if w.any() and moving[w].mean() > 0.5 else "·"
    for i in range(0, len(s), 50):
        P(f"  {a.t0 + i / 10:6.1f}s {s[i:i + 50]}")
    P("Đoạn chuyển động (bắt đầu → kết thúc) và gợi ý cắt xoay [in = bắt đầu+0.22, out = kết thúc+0.5]:")
    for s0, s1 in merged:
        P(f"  {s0:6.2f} → {s1:6.2f}  ({s1 - s0:.2f}s)   gợi ý: in {s0 + 0.22:.2f}  out {s1 + 0.5:.2f}")
    P("Lưu ý: chỉ đúng với clip tripod; kiểm tra lại bằng strip trước khi đưa vào EDL.")


def cmd_strip(c, a):
    from PIL import Image, ImageDraw
    f16 = font(16)
    tiles = []
    for s in a.specs:
        parts = s.split(":")
        clip, t0, t1 = parts[0], float(parts[1]), float(parts[2])
        ev = int(parts[3]) if len(parts) > 3 else 1
        fs = []
        for d in glob.glob(os.path.join(c.work, "an", f"{clip}_*")):
            for p in glob.glob(os.path.join(d, "*.jpg")):
                t = float(os.path.basename(p)[:-4])
                if t0 <= t <= t1:
                    fs.append((t, p))
        fs.sort()
        if not fs:
            P(f"CẢNH BÁO: {clip} {t0}-{t1} chưa có thumbnail (chạy analyze)")
        tiles += [(p, f"{clip[-4:]} {t:.2f}") for t, p in fs[::ev]]
    COLS, TW, TH = 12, 108, 192
    rows = (len(tiles) + COLS - 1) // COLS
    im = Image.new("RGB", (COLS * TW, max(rows, 1) * TH))
    d = ImageDraw.Draw(im)
    for k, (p, l) in enumerate(tiles):
        x, y = (k % COLS) * TW, (k // COLS) * TH
        im.paste(Image.open(p).convert("RGB").resize((TW, TH)), (x, y))
        d.rectangle([x, y, x + TW, y + 18], fill=0)
        d.text((x + 2, y), l, fill=(255, 60, 60), font=f16)
    out = os.path.join(c.review, f"{a.name}.jpg")
    im.save(out, quality=85)
    P(f"{out}  ({len(tiles)} ô)")


# ---------------------------------------------------------------- EDL / render
def load_edl(c, path):
    if not os.path.isabs(path):
        cand = [path, os.path.join(c.out, path), os.path.join(c.out, "edl", path)]
        path = next((p for p in cand if os.path.exists(p)), path)
    e = json.load(open(path))
    tl = 0
    for i, s in enumerate(e["segments"]):
        key = s["clip"] if "/" in s["clip"] else f"{e['folder']}/{s['clip']}"
        cl = c.clip(key)
        if not (0 <= s["in"] < s["out"] <= cl["dur"] + 1e-3):
            sys.exit(f"EDL lỗi đoạn {i} {s['clip']}: in/out {s['in']}-{s['out']} ngoài clip ({cl['dur']:.2f}s)")
        s["_cl"] = cl
        s["_i"] = i
        s["_frames"] = int(round((s["out"] - s["in"]) * OUT_FPS))
        s["_tl"] = tl / OUT_FPS
        tl += s["_frames"]
    e["_frames"] = tl
    e["_path"] = path
    return e


def seg_path(c, e, s):
    return os.path.join(c.work, "seg", e["name"],
                        f"{s['_i']:02d}_{s['clip'].split('/')[-1]}_{s['in']:.2f}_{s['out']:.2f}{ec_color.seg_tag(e, s)}.mp4")


def _render_job(c, e, s):
    o = seg_path(c, e, s)

    def fn(j):
        cl = s["_cl"]; n = s["_frames"]
        tmp = o + ".tmp.mp4"
        src = ["-ss", str(s["in"]), "-t", f"{n / cl['fps'] + 0.3:.3f}",
               "-i", os.path.join(c.root, cl["folder"], cl["file"])]
        if e.get("grade"):
            extra, fc, lab = ec_color.ffmpeg_args(c.out, c.work, e, s, OUT_FPS)
            filt = ["-filter_complex", fc, "-map", lab]
        else:
            extra = []
            filt = ["-vf", f"setpts=N/{OUT_FPS}/TB,scale={OUT_W}:{OUT_H}:flags=lanczos,format=yuv420p,setsar=1"]
        r = subprocess.run(["ffmpeg", "-v", "error", "-threads", "2"] + src + extra + ["-an"] + filt +
                           ["-r", str(OUT_FPS), "-frames:v", str(n)] + ENC + ["-y", tmp])
        if r.returncode == 0:
            os.rename(tmp, o)
    return dict(fn=fn, done=lambda: os.path.exists(o))


def cmd_render(c, a):
    e = load_edl(c, a.edl)
    sd = os.path.join(c.work, "seg", e["name"])
    os.makedirs(sd, exist_ok=True)
    clean_tmp(sd)
    tot = e["_frames"] / OUT_FPS
    P(f"{e['name']}: {len(e['segments'])} cảnh, {tot:.2f}s")
    if not 20 <= tot <= 25.5:
        P(f"CẢNH BÁO: tổng {tot:.2f}s ngoài khoảng 20–25s")
    jobs = [_render_job(c, e, s) for s in e["segments"]]
    left = run_budget(jobs, lambda j: j["fn"](j), a.jobs, a.budget, 60)
    P(f"{len(jobs) - left}/{len(jobs)} đoạn xong. " + ("DONE" if left == 0 else "Chạy lại lệnh."))


def out_path(c, e, suffix):
    return os.path.join(c.out, f"{e['name']}_catalogue_{OUT_W}x{OUT_H}_{OUT_FPS}p{suffix}.mp4")


def cmd_assemble(c, a):
    e = load_edl(c, a.edl)
    segs = [seg_path(c, e, s) for s in e["segments"]]
    miss = [s for s in segs if not os.path.exists(s)]
    if miss:
        sys.exit(f"Còn thiếu {len(miss)} đoạn — chạy render")
    lst = os.path.join(c.work, f"concat_{e['name']}.txt")
    open(lst, "w").write("".join("file '" + s.replace("'", "'\\''") + "'\n" for s in segs))
    out = out_path(c, e, a.suffix)
    if os.path.exists(out) and not a.force:
        sys.exit(f"Đã có {os.path.basename(out)} — dùng --suffix _vN mới hoặc --force để ghi đè")
    r = subprocess.run(["ffmpeg", "-v", "error", "-f", "concat", "-safe", "0", "-i", lst,
                        "-c", "copy", "-movflags", "+faststart", "-y", out])
    P(out if r.returncode == 0 else "LỖI assemble")


def cmd_qc(c, a):
    from PIL import Image, ImageDraw
    e = load_edl(c, a.edl)
    out = out_path(c, e, a.suffix)
    meta = ffprobe_json(out)
    vs = [s for s in meta["streams"] if s["codec_type"] == "video"][0]
    has_a = any(s["codec_type"] == "audio" for s in meta["streams"])
    dur = float(meta["format"]["duration"]); br = int(meta["format"]["bit_rate"]) / 1e6
    ok = vs["width"] == OUT_W and vs["height"] == OUT_H and vs["r_frame_rate"] == f"{OUT_FPS}/1"
    P(f"{os.path.basename(out)}: {vs['width']}x{vs['height']} {vs['r_frame_rate']} {br:.1f}Mbps "
      f"{dur:.2f}s audio={'có' if has_a else 'không'} -> {'OK' if ok and 20 <= dur <= 25.5 else 'KIỂM TRA LẠI'}")
    bd = subprocess.run(["ffmpeg", "-v", "info", "-i", out, "-vf", "blackdetect=d=0.05:pix_th=0.1",
                         "-an", "-f", "null", "-"], capture_output=True, text=True).stderr.count("black_start")
    P(f"Frame đen: {bd}")
    # contact sheet 3 frame/cảnh
    f15 = font(15); TW, TH, COLS = 120, 213, 9
    tiles = []
    tmpd = os.path.join(c.work, "qc_tmp"); os.makedirs(tmpd, exist_ok=True)
    for s in e["segments"]:
        a0 = round(s["_tl"] * OUT_FPS); n = s["_frames"]
        for j, fr in enumerate([a0 + 2, a0 + n // 2, a0 + n - 3]):
            p = os.path.join(tmpd, f"{s['_i']}_{j}.jpg")
            subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{fr / OUT_FPS:.4f}", "-i", out,
                            "-frames:v", "1", "-vf", f"scale={TW}:{TH}", "-y", p])
            tiles.append((p, f"{s['_tl']:.2f}s {s['clip'][-4:]}" if j == 0 else ""))
    rows = (len(tiles) + COLS - 1) // COLS
    im = Image.new("RGB", (COLS * TW, rows * TH)); d = ImageDraw.Draw(im)
    for i, (p, l) in enumerate(tiles):
        x, y = (i % COLS) * TW, (i // COLS) * TH
        if os.path.exists(p):
            im.paste(Image.open(p), (x, y))
        if l:
            d.rectangle([x, y, x + TW, y + 17], fill=0); d.text((x + 2, y), l, fill=(255, 70, 70), font=f15)
    qp = os.path.join(c.review, f"QC_{e['name']}{a.suffix}.jpg"); im.save(qp, quality=85)
    shutil.rmtree(tmpd, ignore_errors=True)
    # timeline md
    L = [f"# {e['name']}{a.suffix} — timeline", "",
         f"{len(e['segments'])} cảnh, {e['_frames'] / OUT_FPS:.2f}s, {OUT_W}x{OUT_H} {OUT_FPS}p", "",
         "| TL in | Phần | Clip | Src in–out | Ghi chú |", "|---|---|---|---|---|"]
    L += [f"| {s['_tl']:.2f}s | {s.get('part', '')} | {s['clip']} | {s['in']:.2f}–{s['out']:.2f}s | {s.get('note', '')} |"
          for s in e["segments"]]
    tp = os.path.join(c.out, f"timeline_{e['name']}{a.suffix}.md"); open(tp, "w").write("\n".join(L) + "\n")
    P(qp); P(tp)


def cmd_status(c, a):
    mf = c.manifest()
    kd = os.path.join(c.work, "kf")
    nk = sum(os.path.exists(os.path.join(kd, x["name"] + ".done")) for x in mf["clips"])
    na = len(glob.glob(os.path.join(c.work, "an", "*", "done")))
    P(f"Clip: {len(mf['clips'])} | keyframe xong: {nk} | cửa sổ analyze xong: {na}")
    for p in sorted(glob.glob(os.path.join(c.out, "edl", "*.json"))):
        e = load_edl(c, p)
        segs = sum(os.path.exists(seg_path(c, e, s)) for s in e["segments"])
        outs = sorted(os.path.basename(x) for x in glob.glob(os.path.join(c.out, f"{e['name']}_catalogue_*.mp4")))
        P(f"EDL {os.path.basename(p)}: {len(e['segments'])} cảnh {e['_frames'] / OUT_FPS:.2f}s | render {segs}/{len(e['segments'])} | output: {', '.join(outs) or '-'}")


def save_edl(e, path):
    clean = {k: v for k, v in e.items() if not k.startswith("_")}
    clean["segments"] = [{k: v for k, v in sg.items() if not k.startswith("_")} for sg in e["segments"]]
    json.dump(clean, open(path, "w"), ensure_ascii=False, indent=1)


def cmd_color_auto(c, a):
    e = load_edl(c, a.edl)
    ref = os.path.join(c.root, a.ref) if not os.path.isabs(a.ref) else a.ref
    times = [float(x) for x in a.ref_times.split(",")]
    g, paths = ec_color.auto(e, c.root, c.work, ref, times, strength=a.strength, sat=a.sat, skin_sat=a.skin_sat)
    lut, exp_lut = ec_color.finalize(e, os.path.join(c.out, "grades"), g)
    e["grade"] = g
    out = a.out if os.path.isabs(a.out) else os.path.join(c.out, "edl", a.out)
    save_edl(e, out)
    P(f"EDL có màu: {out}")
    P(f"Đo: nền footage {g['measured']['base_bg']} -> ref {g['measured']['ref_bg']}, đen p1 {g['measured']['p1']} -> {g['measured']['ref_p1']}, WB gain {g['wb']}")
    P(f"LUT render: {lut}\nLUT cho Premiere (đã gồm WB, KHÔNG gồm chỉnh per-clip): {exp_lut}")
    for s in e["segments"]:
        sg = s["g"]
        P(f"  {s['_i']:02d} {s['clip']:6s} exp {sg['exp']:.3f} ramp {sg['gl']:.3f}->{sg['gr']:.3f} {'nền' if sg['bg'] else 'không thấy nền'}")
    refs = [ec_color.load(os.path.join(c.work, "color", e["name"], f"ref_{t:.2f}.png")) for t in times]
    pv = os.path.join(c.review, f"color_preview_{os.path.splitext(os.path.basename(out))[0]}.jpg")
    ec_color.preview(e, g, paths, refs, pv)
    P(f"Preview (ô đầu = ref; sau đó từng cảnh: gốc | đã chỉnh): {pv}")


# ---------------------------------------------------------------- auto / batch
def _folders(c, only=None):
    fs = sorted(set(x["folder"] for x in c.manifest()["clips"]))
    return [f for f in fs if not only or f in only or ec_auto.slug(f) in only]


def cmd_classify(c, a):
    mf = c.manifest()
    for f in _folders(c, a.folders):
        r = ec_auto.classify(c, f, mf)
        t = {k: sum(1 for x in r["clips"] if x["type"] == k) for k in ("toan", "ban", "can")}
        P(f"{f}: clip chính {r['main']} vào {r['t_in']:.0f}s ra {r['t_out']:.0f}s xoay ~{r['rot'][0]:.0f}-{r['rot'][1]:.0f}s"
          f"{' (đoán)' if r['rot_guess'] else ''} | toàn {t['toan']} bán {t['ban']} cận {t['can']}")


def cmd_auto_edl(c, a):
    mf = c.manifest()
    for f in _folders(c, a.folders):
        p, tot, n, notes = ec_auto.auto_edl(c, f, mf)
        rv = ec_auto.review_sheet(c, p, os.path.join(c.review, f"review_{os.path.basename(p)[:-10]}.jpg"))
        P(f"{f}: {n} cảnh {tot:.1f}s -> {os.path.relpath(p, c.out)} | duyệt: {os.path.relpath(rv, c.out)}"
          + ("".join(f"\n   ! {x}" for x in notes)))


def cmd_review(c, a):
    p = load_edl(c, a.edl)["_path"]
    rv = ec_auto.review_sheet(c, p, os.path.join(c.review, f"review_{os.path.splitext(os.path.basename(p))[0]}.jpg"))
    P(os.path.relpath(rv, c.out))


def cmd_approve(c, a):
    """Duyệt EDL auto: copy edl/<tên>.auto.json -> edl/<tên>.json (approved=true)."""
    for name in a.names:
        src = os.path.join(c.out, "edl", f"{name}.auto.json")
        dst = os.path.join(c.out, "edl", f"{name}.json")
        if not os.path.exists(src):
            sys.exit(f"Không có {src}")
        if os.path.exists(dst) and not a.force:
            sys.exit(f"Đã có {os.path.basename(dst)} — dùng --force nếu muốn thay")
        e = json.load(open(src)); e.pop("auto", None); e["approved"] = True
        json.dump(e, open(dst, "w"), ensure_ascii=False, indent=1)
        P(f"duyệt: edl/{name}.json")


def cmd_batch(c, a):
    if a.stage == "prep":
        mf = c.manifest()
        # 1. keyframes
        kd = os.path.join(c.work, "kf")
        if not all(os.path.exists(os.path.join(kd, x["name"] + ".done")) for x in mf["clips"]):
            cmd_keyframes(c, a)
            if not all(os.path.exists(os.path.join(kd, x["name"] + ".done")) for x in mf["clips"]):
                P("CHẠY LẠI (keyframes chưa xong)"); return
        folders = _folders(c, a.folders)
        # 2. classify
        for f in folders:
            if ec_auto.load_classify(c, f) is None:
                ec_auto.classify(c, f, mf)
        # 3. analyze cửa sổ cần thiết
        targets = [t for f in folders for t in ec_auto.plan_windows(ec_auto.load_classify(c, f))]
        os.makedirs(os.path.join(c.work, "an"), exist_ok=True)
        jobs = []
        for cl, s, d in parse_targets(c, targets):
            done = os.path.join(c.work, "an", f"{cl['name'].split('_')[-1]}_{s:06.2f}", "done")
            jobs.append(dict(fn=lambda j, cl=cl, s=s, d=d: analyze_one(c, cl, s, d),
                             done=lambda p=done: os.path.exists(p)))
        left = run_budget(jobs, lambda j: j["fn"](j), a.jobs, a.budget, 90)
        if left:
            P(f"analyze {len(jobs) - left}/{len(jobs)} — CHẠY LẠI"); return
        # 4. auto EDL + ảnh duyệt
        for f in folders:
            p = os.path.join(c.out, "edl", f"{ec_auto.slug(f)}.auto.json")
            if os.path.exists(p) and not a.force:
                continue
            p, tot, n, notes = ec_auto.auto_edl(c, f, mf)
            rv = ec_auto.review_sheet(c, p, os.path.join(c.review, f"review_{ec_auto.slug(f)}.jpg"))
            P(f"{f}: {n} cảnh {tot:.1f}s | duyệt: {os.path.relpath(rv, c.out)}" + "".join(f"\n   ! {x}" for x in notes))
        P("DONE — xem _review/review_*.jpg, sửa edl/*.auto.json nếu cần, rồi: approve <tên> và batch render")
    else:  # render
        if not a.suffix:
            sys.exit("batch render cần --suffix _vN")
        paths = sorted(p for p in glob.glob(os.path.join(c.out, "edl", "*.json")) if not p.endswith(".auto.json"))
        es = [load_edl(c, p) for p in paths]
        es = [e for e in es if e.get("approved") and (not a.folders or e["name"] in a.folders or e["folder"] in a.folders)]
        es = [e for e in es if not os.path.exists(out_path(c, e, a.suffix))]
        if not es:
            P("Không có EDL đã duyệt cần render (hoặc output đã có)"); return
        jobs = []
        for e in es:
            os.makedirs(os.path.join(c.work, "seg", e["name"]), exist_ok=True)
            for s in e["segments"]:
                jobs.append(_render_job(c, e, s))
        left = run_budget(jobs, lambda j: j["fn"](j), min(a.jobs, 3), a.budget, 60)
        for e in es:
            if all(os.path.exists(seg_path(c, e, s)) for s in e["segments"]):
                ns = SimpleNamespace(edl=e["_path"], suffix=a.suffix, force=False)
                cmd_assemble(c, ns); cmd_qc(c, ns)
        P("DONE" if left == 0 else f"còn {left} đoạn — CHẠY LẠI")


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", required=True, help="folder batch chứa các folder SP")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--budget", type=float, default=165, help="giây tối đa mỗi lần chạy (môi trường giới hạn 180s/lệnh)")
    sp = ap.add_subparsers(dest="cmd", required=True)
    sp.add_parser("init"); sp.add_parser("keyframes"); sp.add_parser("sheets"); sp.add_parser("status")
    x = sp.add_parser("analyze"); x.add_argument("targets", nargs="*"); x.add_argument("--plan")
    x = sp.add_parser("summary"); x.add_argument("clips", nargs="+")
    x.add_argument("--win", type=float, default=1.0); x.add_argument("--step", type=float, default=0.5)
    x = sp.add_parser("activity"); x.add_argument("clip"); x.add_argument("t0", type=float); x.add_argument("t1", type=float)
    x.add_argument("--thr", type=float, default=0)
    x = sp.add_parser("strip"); x.add_argument("name"); x.add_argument("specs", nargs="+")
    x = sp.add_parser("render"); x.add_argument("edl")
    x = sp.add_parser("assemble"); x.add_argument("edl"); x.add_argument("--suffix", default="")
    x.add_argument("--force", action="store_true")
    x = sp.add_parser("qc"); x.add_argument("edl"); x.add_argument("--suffix", default="")
    x = sp.add_parser("classify"); x.add_argument("folders", nargs="*")
    x = sp.add_parser("auto-edl"); x.add_argument("folders", nargs="*")
    x = sp.add_parser("review"); x.add_argument("edl")
    x = sp.add_parser("approve"); x.add_argument("names", nargs="+"); x.add_argument("--force", action="store_true")
    x = sp.add_parser("batch"); x.add_argument("stage", choices=["prep", "render"]); x.add_argument("folders", nargs="*")
    x.add_argument("--suffix", default=""); x.add_argument("--force", action="store_true")
    x = sp.add_parser("color-auto"); x.add_argument("edl"); x.add_argument("--ref", default="Video ref/video Ref.mp4")
    x.add_argument("--ref-times", default="1.5,3.0,20.0", help="các giây ref là cảnh toàn thân nền xám")
    x.add_argument("--out", required=True, help="tên EDL mới, vd tee_den_do_v5.json")
    x.add_argument("--strength", type=float, default=0.8, help="mức làm phẳng chênh sáng trái/phải 0..1")
    x.add_argument("--sat", type=float, default=1.05); x.add_argument("--skin-sat", type=float, default=1.25)
    a = ap.parse_args()
    if a.cmd == "render" and a.jobs == 4:
        a.jobs = 3
    c = Ctx(a.root)
    globals()["cmd_" + a.cmd.replace("-", "_")](c, a)


if __name__ == "__main__":
    main()
