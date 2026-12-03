"""ec_color.py — chỉnh màu theo ref cho harness ec.py.

Mô hình màu (áp cho từng đoạn, theo thứ tự):
  1. ramp ngang (làm phẳng chênh sáng trái/phải của nền)  — per-clip, ≤1
  2. exp × wb (phơi sáng per-clip để nền đồng nhất + cân bằng trắng theo nền) — colorchannelmixer
  3. LUT 3D: tone curve theo độ sáng (shadow/contrast/nền) + saturation (+ riêng tông da)
Tham số lưu trong EDL: e["grade"] = {wb, curve, sat, skin_sat, lut}, mỗi segment s["g"] = {exp, gl, gr}.
"""
import json, os, subprocess, hashlib
import numpy as np

PATCH_L = (.03, .15, .30, .60)   # x0,x1,y0,y1 — vùng nền trái giữa khung
PATCH_R = (.85, .97, .30, .60)


# ---------------------------------------------------------------- math
def pchip(xs, ys, x):
    xs = np.asarray(xs, float); ys = np.asarray(ys, float)
    h = np.diff(xs); d = np.diff(ys) / h
    m = np.zeros_like(ys)
    for k in range(1, len(xs) - 1):
        if d[k - 1] * d[k] > 0:
            w1 = 2 * h[k] + h[k - 1]; w2 = h[k] + 2 * h[k - 1]
            m[k] = (w1 + w2) / (w1 / d[k - 1] + w2 / d[k])
    m[0] = d[0]; m[-1] = d[-1]
    i = np.clip(np.searchsorted(xs, x) - 1, 0, len(xs) - 2)
    t = (x - xs[i]) / h[i]
    return ((2 * t**3 - 3 * t**2 + 1) * ys[i] + (t**3 - 2 * t**2 + t) * h[i] * m[i]
            + (-2 * t**3 + 3 * t**2) * ys[i + 1] + (t**3 - t**2) * h[i] * m[i + 1])


def lum(a):
    return 0.2126 * a[..., 0] + 0.7152 * a[..., 1] + 0.0722 * a[..., 2]


def tone_fn(g, with_wb=False):
    """LUT function: rgb[0..1] -> rgb. with_wb=True để xuất LUT dùng trong Premiere."""
    pts = np.array(g["curve"], float) / 255.0
    wb = np.array(g["wb"]) if with_wb else np.ones(3)
    sat, skin = g.get("sat", 1.0), g.get("skin_sat", 1.0)

    def f(rgb):
        a = rgb * wb
        L = lum(a)
        L2 = pchip(pts[:, 0], pts[:, 1], np.clip(L, 0, 1))
        r = np.where(L > 1e-4, L2 / np.maximum(L, 1e-4), 1.0)
        a = a * r[..., None]
        mx = a.max(-1); mn = a.min(-1); c = mx - mn + 1e-6
        hue = np.where(mx == a[..., 0], ((a[..., 1] - a[..., 2]) / c) % 6,
                       np.where(mx == a[..., 1], (a[..., 2] - a[..., 0]) / c + 2,
                                (a[..., 0] - a[..., 1]) / c + 4)) * 60
        w = np.exp(-((hue - 25) / 14) ** 2) * np.clip(c / 0.08, 0, 1)
        s = sat * (1 + (skin - 1) * w)
        a = L2[..., None] + (a - L2[..., None]) * s[..., None]
        return np.clip(a, 0, 1)
    return f


def write_cube(f, path, n=33, title="coolmate_catalogue"):
    x = np.linspace(0, 1, n)
    b, g, r = np.meshgrid(x, x, x, indexing="ij")
    out = f(np.stack([r, g, b], -1).reshape(-1, 3))
    with open(path, "w") as fh:
        fh.write(f'TITLE "{title}"\nLUT_3D_SIZE {n}\n')
        fh.writelines(f"{v[0]:.6f} {v[1]:.6f} {v[2]:.6f}\n" for v in out)


def apply_seg(img, g, sg):
    """Mô phỏng đúng chuỗi render trên ảnh numpy (để preview)."""
    h, w = img.shape[:2]
    ramp = np.linspace(sg.get("gl", 1), sg.get("gr", 1), w)[None, :, None]
    a = img * ramp * sg.get("exp", 1) * np.array(g["wb"])
    return tone_fn(g)(np.clip(a, 0, 1))


# ---------------------------------------------------------------- io
def grab(src, t, out, rgb48=True):
    vf = "scale=1080:1920:flags=lanczos:in_color_matrix=bt709:in_range=tv,format=" + ("rgb48le" if rgb48 else "rgb24")
    subprocess.run(["ffmpeg", "-v", "error", "-threads", "1", "-ss", f"{t:.3f}", "-i", src,
                    "-frames:v", "1", "-vf", vf, "-y", out])


def load(p):
    import cv2
    a = cv2.imread(p, cv2.IMREAD_UNCHANGED)[:, :, ::-1].astype(np.float64)
    return a / (65535 if a.dtype != np.uint8 and a.max() > 255 else 255)


def patch(a, box):
    h, w = a.shape[:2]; x0, x1, y0, y1 = box
    return a[int(y0 * h):int(y1 * h), int(x0 * w):int(x1 * w)].reshape(-1, 3)


def bg_info(a):
    """Trả về (L_left, L_right, rgb_mean) nếu 2 bên là nền xám, bên nào không phải nền -> None."""
    res = []
    for box in (PATCH_L, PATCH_R):
        p = patch(a, box); m = p.mean(0); Lp = lum(p)
        ok = (Lp.mean() > 0.42 and abs(m[0] - m[1]) < 0.035 and abs(m[2] - m[1]) < 0.045
              and Lp.std() < 0.05)
        res.append((float(np.median(Lp)), m) if ok else None)
    return res


# ---------------------------------------------------------------- auto
def auto(e, root, work, ref_path, ref_full, strength=0.8, sat=1.05, skin_sat=1.25, jobs=4):
    from concurrent.futures import ThreadPoolExecutor
    cd = os.path.join(work, "color", e["name"]); os.makedirs(cd, exist_ok=True)
    # ref
    refs = []
    for t in ref_full:
        p = os.path.join(cd, f"ref_{t:.2f}.png")
        if not os.path.exists(p):
            grab(ref_path, t, p, rgb48=False)
        refs.append(load(p))
    ref_bg = float(np.median([np.median(lum(patch(r, b))) for r in refs for b in (PATCH_L, PATCH_R)]))
    ref_p1 = float(np.median([np.percentile(lum(r), 1) for r in refs]))
    # frames giữa mỗi đoạn
    def g1(s):
        p = os.path.join(cd, f"seg{s['_i']:02d}_{s['clip'].split('/')[-1]}_{s['in']:.2f}.png")
        if not os.path.exists(p):
            cl = s["_cl"]
            grab(os.path.join(root, cl["folder"], cl["file"]), (s["in"] + s["out"]) / 2, p)
        return p
    with ThreadPoolExecutor(jobs) as ex:
        paths = list(ex.map(g1, e["segments"]))
    info = []
    for s, p in zip(e["segments"], paths):
        a = load(p); bl, br = bg_info(a)
        gl = gr = 1.0; flat = None
        if bl and br:
            L, R = bl[0], br[0]
            if R > L: gr = (L / R) ** strength
            else: gl = (R / L) ** strength
            flat = (L * gl + R * gr) / 2
        elif bl or br:
            flat = (bl or br)[0]
        info.append(dict(a=a, gl=gl, gr=gr, flat=flat, rgb=[x[1] for x in (bl, br) if x]))
    full = [k for k, s in enumerate(e["segments"])
            if info[k]["flat"] and any(w in s.get("part", "") for w in ("Xoay", "Bước", "Kết"))]
    if not full:
        full = [k for k in range(len(info)) if info[k]["flat"]]
    if not full:
        raise SystemExit("Không tìm thấy cảnh có nền xám để đo — cần ít nhất 1 cảnh toàn thân/bán thân")
    base = float(np.median([info[k]["flat"] for k in full]))
    rgbs = np.array([m for k in full for m in info[k]["rgb"]])
    m = rgbs.mean(0)
    ref_rgb = np.array([np.mean([patch(r, b).mean(0) for r in refs for b in (PATCH_L, PATCH_R)], 0)]).ravel()
    tgt = ref_rgb / ref_rgb[1]; cur = m / m[1]
    wb = [float(tgt[0] / cur[0]), 1.0, float(tgt[2] / cur[2])]
    # per-seg exp
    for s, inf in zip(e["segments"], info):
        exp = base / inf["flat"] if inf["flat"] else 1.0
        exp = float(np.clip(exp, 0.85, 1.15))
        s["g"] = dict(exp=round(exp, 4), gl=round(inf["gl"], 4), gr=round(inf["gr"], 4),
                      bg=bool(inf["flat"]))
    # black point từ các cảnh toàn thân sau flatten/exp/wb
    p1s = []
    for k in full:
        s = e["segments"][k]; a = info[k]["a"]
        ramp = np.linspace(s["g"]["gl"], s["g"]["gr"], a.shape[1])[None, :, None]
        p1s.append(np.percentile(lum(a * ramp * s["g"]["exp"] * np.array(wb)), 1))
    p1f = float(np.median(p1s)) * 255; B = base * 255; RB = ref_bg * 255; RP = ref_p1 * 255
    curve = [[0, 0], [round(p1f, 1), round(min(RP, p1f), 1)], [60, 57], [110, 116],
             [round(B - 20, 1), round(RB - 38, 1)], [round(B, 1), round(RB, 1)],
             [round(min(B + 38, 235), 1), round(min(RB + 12, 238), 1)], [255, 242]]
    # đảm bảo tăng dần
    for i in range(1, len(curve)):
        curve[i][0] = max(curve[i][0], curve[i - 1][0] + 1); curve[i][1] = max(curve[i][1], curve[i - 1][1] + 0.5)
    g = dict(wb=[round(x, 4) for x in wb], curve=curve, sat=sat, skin_sat=skin_sat,
             ref=os.path.relpath(ref_path, root), ref_full=ref_full,
             measured=dict(base_bg=round(B, 1), ref_bg=round(RB, 1), p1=round(p1f, 1), ref_p1=round(RP, 1)))
    return g, paths


def finalize(e, out_dir, g):
    """Ghi LUT render (không WB) + LUT xuất cho Premiere (có WB)."""
    os.makedirs(out_dir, exist_ok=True)
    h = hashlib.md5(json.dumps({k: g[k] for k in ("curve", "sat", "skin_sat")}, sort_keys=True).encode()).hexdigest()[:6]
    lut = os.path.join(out_dir, f"{e['name']}_tone_{h}.cube")
    write_cube(tone_fn(g), lut)
    exp_lut = os.path.join(out_dir, f"{e['name']}_premiere_{h}.cube")
    write_cube(tone_fn(g, with_wb=True), exp_lut, title=f"coolmate_{e['name']}")
    g["lut"] = os.path.basename(lut)
    return lut, exp_lut


def seg_tag(e, s):
    g = e.get("grade")
    if not g:
        return ""
    key = json.dumps(dict(l=g.get("lut"), wb=g["wb"], s=s.get("g", {})), sort_keys=True)
    return "_c" + hashlib.md5(key.encode()).hexdigest()[:8]


def ramp_png(work, gl, gr):
    import cv2
    d = os.path.join(work, "maps"); os.makedirs(d, exist_ok=True)
    p = os.path.join(d, f"ramp_{gl:.4f}_{gr:.4f}.png")
    if not os.path.exists(p):
        m = np.tile(np.linspace(gl, gr, 1080)[None, :, None], (1920, 1, 3))
        cv2.imwrite(p, np.round(m * 65535).astype(np.uint16))
    return p


def ffmpeg_args(c_out, work, e, s, fps_out=60):
    """Trả về (extra_inputs, filter_complex, map_label) cho đoạn có grade."""
    g = e["grade"]; sg = s.get("g", {})
    exp = sg.get("exp", 1.0); wb = g["wb"]
    lut = os.path.join(c_out, "grades", g["lut"])
    base = (f"[0:v]setpts=N/{fps_out}/TB,scale=1080:1920:flags=lanczos:in_color_matrix=bt709:in_range=tv,"
            "format=gbrp16le")
    tail = (f"colorchannelmixer=rr={exp * wb[0]:.5f}:gg={exp * wb[1]:.5f}:bb={exp * wb[2]:.5f},"
            f"lut3d=file='{lut}':interp=tetrahedral,scale=out_color_matrix=bt709:out_range=tv,format=yuv420p[o]")
    gl, gr = sg.get("gl", 1.0), sg.get("gr", 1.0)
    if abs(gl - 1) < 1e-3 and abs(gr - 1) < 1e-3:
        return [], f"{base},{tail}", "[o]"
    mp = ramp_png(work, gl, gr)
    dur = s["_frames"] / fps_out + 0.5
    inputs = ["-loop", "1", "-framerate", str(fps_out), "-t", f"{dur:.2f}", "-i", mp]
    fc = (f"{base}[a];[1:v]setpts=N/{fps_out}/TB,format=gbrp16le[m];"
          f"[a][m]blend=all_expr='A*B/65535',{tail}")
    return inputs, fc, "[o]"


def preview(e, g, paths, ref_imgs, out_path):
    import cv2
    rows = []
    for s, p in zip(e["segments"], paths):
        a = load(p); b = apply_seg(a, g, s.get("g", {}))
        row = np.hstack([cv2.resize(x, (216, 384)) for x in (a, b)])
        rows.append(row)
    rr = [cv2.resize(r, (216, 384)) for r in ref_imgs]
    tiles = [np.hstack(rr[:2]) if len(rr) > 1 else np.hstack([rr[0], rr[0]])] + rows
    cols = 4
    while len(tiles) % cols:
        tiles.append(np.zeros_like(tiles[0]))
    grid = np.vstack([np.hstack(tiles[i:i + cols]) for i in range(0, len(tiles), cols)])
    cv2.imwrite(out_path, (np.clip(grid, 0, 1)[..., ::-1] * 255).astype(np.uint8), [cv2.IMWRITE_JPEG_QUALITY, 88])
