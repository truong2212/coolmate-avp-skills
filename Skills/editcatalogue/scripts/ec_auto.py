"""ec_auto.py — tự đề xuất EDL + ảnh duyệt gọn cho harness ec.py (skill editcatalogue).

Luồng:
  classify(folder)  : dùng keyframe (1 khung/giây) -> loại clip (toàn/bán/cận), lúc mẫu vào/ra,
                      vùng xoay (dựa vào bề ngang silhouette), cửa sổ cần analyze.
  plan_windows()    : danh sách cửa sổ analyze 30fps (chỉ chỗ cần, để tiết kiệm giải mã).
  auto_edl(folder)  : từ dữ liệu analyze -> chọn bước vào, 3 lần xoay, bán/cận đang thao tác,
                      hành động, bước ra; tổng 20–25s; ghi edl/<tên>.auto.json (kèm lý do, điểm).
  review_sheet(edl) : 1 ảnh nhỏ / video (3 khung mỗi cảnh, từ thumbnail đã có — không cần render).

Quy tắc dựng giữ nguyên skill: xoay vào giữa động tác (+0.22s) và giữ ~0.5s sau khi dừng;
cảnh bán/cận chỉ lấy đoạn đang thao tác hoặc máy đang chuyển động mượt; không trùng đoạn.
Claude vẫn phải xem ảnh duyệt, sửa EDL nếu cần (nhất là biểu cảm mặt, trước/sau), rồi mới render.
"""
import glob, json, os, re
import numpy as np

# ---- tham số (chỉnh tại đây nếu cần) ----
EMPTY_BG = 0.985          # tỉ lệ nền ≥ ngưỡng này = khung trống (mẫu chưa vào / đã ra)
FULL_BG, CLOSE_BG = 0.55, 0.18   # bg_frac: > FULL = toàn thân, < CLOSE = cận, giữa = bán thân
TURN_IN, TURN_HOLD = 0.22, 0.5   # cắt xoay: vào sau khi bắt đầu xoay, giữ sau khi dừng
TARGET, MAX_TOTAL, MIN_TOTAL = 24.0, 25.0, 20.0
MAX_ANALYZE_CLIPS = 12    # số clip bán/cận tối đa đem analyze mỗi SP
WIN_DETAIL = 8.0          # độ dài cửa sổ analyze cho clip bán/cận dài


def slug(s):
    s = re.sub(r"[^0-9A-Za-z]+", "_", s.strip()).strip("_").lower()
    return s or "sp"


def code(name):
    return name.split("_")[-1]


# ---------------------------------------------------------------- io
def _imread(p, gray=False):
    import cv2
    a = cv2.imread(p, cv2.IMREAD_GRAYSCALE if gray else cv2.IMREAD_COLOR)
    if a is None:
        return None
    return a.astype(np.float32) if gray else a[:, :, ::-1].astype(np.float32)


def kf_list(work, cl):
    out = []
    for p in sorted(glob.glob(os.path.join(work, "kf", cl["name"], "*.jpg"))):
        out.append((int(os.path.basename(p)[:-4]) / cl["fps"], p))
    return out


def an_dirs(work, clip_code):
    return sorted(d for d in glob.glob(os.path.join(work, "an", f"{clip_code}_*"))
                  if os.path.exists(os.path.join(d, "done")))


def load_motion(work, clip_code):
    rows = []
    for d in an_dirs(work, clip_code):
        m = np.loadtxt(os.path.join(d, "motion.csv"), delimiter=",", ndmin=2)
        if len(m) and m.shape[1] >= 6:
            rows.append(m)
    if not rows:
        return None
    m = np.vstack(rows)
    return m[np.argsort(m[:, 0])]


def thumbs(work, clip_code):
    out = []
    for d in an_dirs(work, clip_code):
        for p in glob.glob(os.path.join(d, "*.jpg")):
            out.append((float(os.path.basename(p)[:-4]), p))
    return sorted(out)


def nearest_thumb(th, t):
    if not th:
        return None
    i = int(np.argmin([abs(x[0] - t) for x in th]))
    return th[i][1] if abs(th[i][0] - t) < 0.4 else None


# ---------------------------------------------------------------- mask / silhouette
def bg_model(kfs_all):
    """kfs_all: list (clip_name, t, path). Tìm khung trống (độ lệch chuẩn thấp nhất) làm nền.
    Trả (màu nền, ảnh nền hoặc None, tên clip của ảnh nền) — ảnh nền chỉ dùng cho đúng clip đó (tripod)."""
    best, best_std, src = None, 1e9, None
    for name, t, p in kfs_all:
        a = _imread(p)
        if a is None:
            continue
        s = float(a.std(axis=(0, 1)).mean())
        if s < best_std:
            best, best_std, src = a, s, name
    if best is None:
        return None, None, None
    color = np.median(best.reshape(-1, 3), 0)
    return color, (best if best_std < 22 else None), src


def subject_mask(a, bg_color, bg_img=None):
    if bg_img is not None and bg_img.shape == a.shape:
        return np.abs(a - bg_img).max(-1) > 26
    d = np.abs(a - bg_color).max(-1)
    chroma = a.max(-1) - a.min(-1)
    return (d > 38) | (chroma > 22)


def mask_stats(m):
    bg = 1.0 - float(m.mean())
    cols = np.where(m.mean(0) > 0.06)[0]
    width = (cols[-1] - cols[0] + 1) / m.shape[1] if len(cols) else 0.0
    return bg, width


# ---------------------------------------------------------------- classify
def classify(c, folder, mf):
    clips = [x for x in mf["clips"] if x["folder"] == folder]
    work = c.work
    allk = [(cl["name"], t, p) for cl in clips for (t, p) in kf_list(work, cl)]
    bg_color, bg_img, bg_src = bg_model(allk)
    if bg_color is None:
        raise SystemExit(f"{folder}: chưa có keyframe")
    info = []
    for cl in clips:
        ks = kf_list(work, cl)
        st = []
        prev = None
        for t, p in ks:
            a = _imread(p)
            same_frame = bg_img is not None and cl["name"] == bg_src and a.shape == bg_img.shape
            m = subject_mask(a, bg_color, bg_img if same_frame else None)
            bgf, w = mask_stats(m)
            act = float(np.abs(a - prev).mean()) if prev is not None and prev.shape == a.shape else 0.0
            prev = a
            st.append(dict(t=round(t, 2), bg=round(bgf, 3), w=round(w, 3), act=round(act, 2)))
        bgs = [x["bg"] for x in st if x["bg"] < EMPTY_BG] or [x["bg"] for x in st] or [0]
        med = float(np.median(bgs))
        typ = "toan" if med > FULL_BG else ("can" if med < CLOSE_BG else "ban")
        info.append(dict(name=cl["name"], code=code(cl["name"]), dur=cl["dur"], type=typ,
                         bg=round(med, 3), act=round(float(np.mean([x["act"] for x in st[1:]] or [0])), 2), kf=st))
    # clip toàn thân chính: dài nhất trong loại toàn thân, có khung trống ở đầu/cuối
    fulls = [x for x in info if x["type"] == "toan"]
    main = max(fulls, key=lambda x: x["dur"]) if fulls else max(info, key=lambda x: x["dur"])
    st = main["kf"]
    present = [x for x in st if x["bg"] < EMPTY_BG]
    t_in = present[0]["t"] if present else 0.0
    t_out = present[-1]["t"] if present else main["dur"]
    # vùng xoay: 2 khung nghiêng (bề ngang hẹp) cách nhau 3–8s, ở giữa có khung rộng
    mid = [x for x in st if t_in + 1 <= x["t"] <= t_out - 1 and x["bg"] < EMPTY_BG]
    rot = None
    if mid:
        wmed = float(np.median([x["w"] for x in mid]))
        narrow = [x for x in mid if x["w"] < 0.78 * wmed]
        for i, a in enumerate(narrow):
            for b in narrow[i + 1:]:
                if 3 <= b["t"] - a["t"] <= 8 and any(a["t"] < x["t"] < b["t"] and x["w"] >= 0.9 * wmed for x in mid):
                    rot = (max(t_in + 1, a["t"] - 3.5), min(t_out - 1, b["t"] + 3.0))
                    break
            if rot:
                break
    rot_guess = rot is None
    if rot is None:
        m0 = (t_in + t_out) / 2
        rot = (max(0, m0 - 8), min(main["dur"], m0 + 8))
    res = dict(folder=folder, name=slug(folder), main=main["code"], t_in=t_in, t_out=t_out,
               rot=[round(rot[0], 2), round(rot[1], 2)], rot_guess=rot_guess,
               bg_color=[round(float(x), 1) for x in bg_color], clips=info)
    d = os.path.join(work, "auto"); os.makedirs(d, exist_ok=True)
    json.dump(res, open(os.path.join(d, f"{slug(folder)}.classify.json"), "w"), ensure_ascii=False, indent=1)
    return res


def load_classify(c, folder):
    p = os.path.join(c.work, "auto", f"{slug(folder)}.classify.json")
    return json.load(open(p)) if os.path.exists(p) else None


# ---------------------------------------------------------------- plan
def plan_windows(cls):
    """-> list target 'Folder/CODE:a-b,c-d' cho ec.py analyze."""
    f = cls["folder"]
    main = next(x for x in cls["clips"] if x["code"] == cls["main"])
    D = main["dur"]
    w = [(max(0, cls["t_in"] - 1.5), min(D, cls["t_in"] + 3.5)),
         (cls["rot"][0], cls["rot"][1]),
         (max(0, cls["t_out"] - 3.0), min(D, cls["t_out"] + 1.5))]
    # gộp cửa sổ chồng nhau
    w.sort(); merged = []
    for a, b in w:
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(b, merged[-1][1]))
        else:
            merged.append((a, b))
    out = [f"{f}/{main['code']}:" + ",".join(f"{a:.2f}-{b:.2f}" for a, b in merged)]
    others = [x for x in cls["clips"] if x["code"] != cls["main"]]
    others.sort(key=lambda x: -x["act"])
    for x in sorted(others[:MAX_ANALYZE_CLIPS], key=lambda x: x["name"]):
        if x["dur"] <= WIN_DETAIL + 1:
            out.append(f"{f}/{x['code']}")
        else:
            ks = x["kf"]
            best, bs = 1.0, -1
            for i in range(len(ks)):
                t0 = ks[i]["t"]
                if t0 < 0.5 or t0 + WIN_DETAIL > x["dur"] - 0.5:
                    continue
                s = sum(k["act"] for k in ks if t0 <= k["t"] <= t0 + WIN_DETAIL)
                if s > bs:
                    best, bs = t0, s
            out.append(f"{f}/{x['code']}:{best:.2f}-{best + WIN_DETAIL:.2f}")
    return out


# ---------------------------------------------------------------- motion helpers
def smooth(x, k=6):
    return np.convolve(x, np.ones(k) / k, mode="same") if len(x) >= k else x


def segments(t, d, thr=None, merge=0.35, minlen=0.25):
    ds = smooth(d)
    if thr is None:
        thr = max(min(np.percentile(ds, 30) * 2.2, np.percentile(ds, 90) * 0.7), 0.6)
    mv = ds > thr
    segs, i = [], 0
    while i < len(t):
        if mv[i]:
            j = i
            while j < len(t) and mv[j]:
                j += 1
            if t[j - 1] - t[i] >= minlen:
                segs.append([float(t[i]), float(t[j - 1])])
            i = j
        else:
            i += 1
    out = []
    for s in segs:
        if out and s[0] - out[-1][1] < merge:
            out[-1][1] = s[1]
        else:
            out.append(s)
    return out, float(thr), ds


def cam_windows(m, minlen=1.0):
    """Đoạn máy chuyển động mượt (pan/tilt/zoom) từ dx,dy,scale."""
    t = m[:, 0]
    mag = smooth(np.abs(m[:, 1]) + np.abs(m[:, 2]) + np.abs(np.log(np.maximum(m[:, 3], 1e-6))) * 200, 15)
    jit = np.zeros_like(t)
    ddx = np.abs(np.diff(m[:, 1], prepend=m[0, 1])) + np.abs(np.diff(m[:, 2], prepend=m[0, 2]))
    jit = smooth(ddx, 15)
    ok = (mag > 0.35) & (jit < 1.0)
    out, i = [], 0
    while i < len(t):
        if ok[i]:
            j = i
            while j < len(t) and ok[j]:
                j += 1
            if t[j - 1] - t[i] >= minlen:
                out.append([float(t[i]), float(t[j - 1]), float(mag[i:j].mean()), float(jit[i:j].mean())])
            i = j
        else:
            i += 1
    return out


def silhouette_width(work, clip_code, t, bg_gray, bg_img_small=None):
    p = nearest_thumb(thumbs(work, clip_code), t)
    if not p:
        return None
    g = _imread(p, gray=True)
    if bg_img_small is not None and bg_img_small.shape == g.shape:
        m = np.abs(g - bg_img_small) > 22
    else:
        m = np.abs(g - bg_gray) > 30
    return mask_stats(m)


# ---------------------------------------------------------------- auto EDL
def auto_edl(c, folder, mf):
    import cv2
    cls = load_classify(c, folder)
    if cls is None:
        raise SystemExit(f"{folder}: chưa classify")
    work = c.work
    main = cls["main"]
    durs = {x["code"]: x["dur"] for x in cls["clips"]}
    types = {x["code"]: x["type"] for x in cls["clips"]}
    m = load_motion(work, main)
    if m is None:
        raise SystemExit(f"{folder}: clip chính {main} chưa analyze")
    t, d = m[:, 0], m[:, 5]
    notes = []
    if cls.get("rot_guess"):
        notes.append("vùng xoay đoán theo giữa clip (không thấy dáng nghiêng rõ) — kiểm tra kỹ")
    bgc = np.array(cls["bg_color"]); bg_gray = float(0.299 * bgc[0] + 0.587 * bgc[1] + 0.114 * bgc[2])
    # ảnh nền nhỏ cho silhouette (khung trống đầu clip chính, nếu có)
    bg_small = None
    th_main = thumbs(work, main)
    if th_main:
        early = [x for x in th_main if x[0] < cls["t_in"] - 0.3]
        if early:
            bg_small = _imread(early[0][1], gray=True)

    def win(a, b):
        k = (t >= a) & (t <= b)
        return t[k], d[k]

    # 1. bước vào
    tw, dw = win(cls["t_in"] - 1.5, cls["t_in"] + 3.5)
    segs, thr, _ = segments(tw, dw)
    if segs:
        s0 = segs[0]
        walk = [round(s0[0], 2), round(min(s0[1], s0[0] + 1.9), 2)]
        if walk[1] - walk[0] < 1.0:
            walk[1] = round(walk[0] + 1.3, 2)
    else:
        walk = [round(max(0, cls["t_in"] - 0.3), 2), round(cls["t_in"] + 1.3, 2)]
        notes.append("bước vào: không dò được chuyển động, lấy theo keyframe")
    # 2. xoay
    tr, dr = win(cls["rot"][0], cls["rot"][1])
    rs, thr, _ = segments(tr, dr)
    rs = [s for s in rs if 0.25 <= s[1] - s[0] <= 2.6]

    def width_at(tt):
        r = silhouette_width(work, main, tt, bg_gray, bg_small)
        return r[1] if r else None
    best, bscore = None, -1
    for i in range(len(rs) - 2):
        trio = rs[i:i + 3]
        if any(trio[k + 1][0] - trio[k][1] > 5 for k in range(2)):
            continue
        holds = [min(s[1] + 0.4, (rs[i + k + 1][0] if i + k + 1 < len(rs) else s[1] + 0.8) - 0.05)
                 for k, s in enumerate(trio)]
        w0 = width_at(trio[0][0] - 0.3)
        ws = [width_at(h) for h in holds]
        score = 0
        if w0 and all(ws):
            score += int(ws[0] < 0.85 * w0) + int(ws[1] > ws[0] * 1.1) + int(ws[2] < ws[1] * 0.9)
        score += 0.01 * (10 - i)  # ưu tiên sớm
        if score > bscore:
            best, bscore = (i, trio), score
    rot_segs = []
    if best:
        i, trio = best
        for k, s in enumerate(trio):
            nxt = rs[i + k + 1][0] if i + k + 1 < len(rs) else s[1] + TURN_HOLD + 0.2
            a = s[0] + TURN_IN
            b = min(s[1] + TURN_HOLD, nxt - 0.05)
            if b - a < 0.8:
                b = a + 0.8
            rot_segs.append([round(a, 2), round(b, 2)])
        if bscore < 2:
            notes.append("xoay: không chắc thứ tự trước/nghiêng/sau — kiểm tra ảnh duyệt")
    else:
        notes.append("xoay: không dò đủ 3 lần xoay — cần chọn tay")
    # 3. bước ra
    tx, dx_ = win(cls["t_out"] - 3.0, cls["t_out"] + 1.5)
    xs, _, _ = segments(tx, dx_)
    if xs:
        s = xs[-1]
        exit_ = [round(max(s[0], s[1] - 1.5), 2), round(min(durs[main] - 0.05, s[1] + 0.15), 2)]
    else:
        exit_ = [round(cls["t_out"] - 1.0, 2), round(min(durs[main] - 0.05, cls["t_out"] + 0.3), 2)]
        notes.append("bước ra: không dò được, lấy theo keyframe")
    fixed = [("Bước vào", main, walk, "đang bước vào")]
    names = ["Xoay trước→nghiêng", "Xoay nghiêng→sau", "Xoay sau→nghiêng"]
    fixed += [(names[k], main, rot_segs[k], "vào giữa xoay + nghỉ 0.5s") for k in range(len(rot_segs))]
    T_fixed = sum(b - a for _, _, (a, b), _ in fixed) + (exit_[1] - exit_[0])

    # 4. ứng viên bán/cận/hành động
    cands = []
    for x in cls["clips"]:
        cc = x["code"]
        if cc == main:
            continue
        mm = load_motion(work, cc)
        if mm is None:
            continue
        tt, dd = mm[:, 0], mm[:, 5]
        segs, thr, ds = segments(tt, dd)
        D = durs[cc]
        for s in segs:
            a, b = s
            if b - a < 0.6:
                continue
            if b - a > 2.4:  # lấy 2.2s có hoạt động cao nhất
                best_a, bs = a, -1
                for a2 in np.arange(a, b - 2.2 + 1e-6, 0.1):
                    k = (tt >= a2) & (tt <= a2 + 2.2)
                    v = ds[k].mean() if k.any() else 0
                    if v > bs:
                        best_a, bs = a2, v
                a, b = float(best_a), float(best_a + 2.2)
            k = (tt >= a) & (tt <= b)
            act = float(ds[k].mean() / max(thr, 1e-6)) if k.any() else 0
            score = min(act, 3.0) - abs((b - a) - 1.7) * 0.3
            why = f"thao tác {b - a:.1f}s"
            if x["type"] in ("ban", "toan") and b > 0.85 * D:
                score -= 1.0; why += ", sát cuối clip"
            cands.append(dict(code=cc, type=x["type"], a=round(a, 2), b=round(b, 2), score=round(score, 2),
                              act=act, act_abs=float(ds[k].mean()) if k.any() else 0, kind="thao_tac", why=why))
        for a, b, mag, jit in cam_windows(mm):
            if b - a > 2.4:
                mid = (a + b) / 2; a, b = mid - 1.1, mid + 1.1
            score = 1.0 + min(mag, 3) * 0.3 - jit * 0.5 - abs((b - a) - 1.7) * 0.3
            cands.append(dict(code=cc, type=x["type"], a=round(a, 2), b=round(b, 2), score=round(score, 2),
                              act=0, kind="may", why=f"máy chuyển động mượt {b - a:.1f}s"))
    # hành động: đoạn hoạt động dài và mạnh ở clip bán/toàn (chạy tại chỗ, vươn tay)
    action = None
    act_pool = [cd for cd in cands if cd["kind"] == "thao_tac" and cd["type"] in ("ban", "toan")
                and cd["b"] - cd["a"] >= 1.8]
    if act_pool:
        action = max(act_pool, key=lambda z: z["act_abs"])
        action = dict(action, why=action["why"] + ", hành động mạnh nhất")

    def overlap(p, q):
        return p["code"] == q["code"] and not (p["b"] <= q["a"] - 0.2 or p["a"] >= q["b"] + 0.2)
    chosen = []
    used = [action] if action else []
    budget = TARGET - T_fixed - ((action["b"] - action["a"]) if action else 0)
    pool = sorted(cands, key=lambda z: -z["score"])
    per_clip = {}

    def take(z):
        nonlocal budget
        if any(overlap(z, u) for u in used + chosen):
            return False
        if per_clip.get(z["code"], 0) >= 2:
            return False
        if (z["b"] - z["a"]) > budget + 0.6:
            return False
        chosen.append(z); per_clip[z["code"]] = per_clip.get(z["code"], 0) + 1
        budget -= z["b"] - z["a"]
        return True
    # ưu tiên: 2 cảnh bán thân (khác clip), rồi cận (mỗi clip 1), rồi phần còn lại
    for z in pool:
        if sum(1 for q in chosen if q["type"] == "ban") >= 2:
            break
        if z["type"] == "ban" and per_clip.get(z["code"], 0) == 0:
            take(z)
    for z in pool:
        if budget < 0.9:
            break
        if z["type"] == "can" and per_clip.get(z["code"], 0) == 0:
            take(z)
    for z in pool:
        if budget < 0.9:
            break
        take(z)
    # thứ tự: bán thân (theo tên file), cận (theo tên file), hành động, bước ra
    order = {x["code"]: i for i, x in enumerate(sorted(cls["clips"], key=lambda y: y["name"]))}
    ban = sorted([z for z in chosen if z["type"] != "can"], key=lambda z: (order[z["code"]], z["a"]))
    can = sorted([z for z in chosen if z["type"] == "can"], key=lambda z: (order[z["code"]], z["a"]))
    segs_out = [dict(part=p, clip=cc, **{"in": ab[0], "out": ab[1]}, note=n) for p, cc, ab, n in fixed]
    for z in ban:
        segs_out.append(dict(part="Bán thân - " + ("máy" if z["kind"] == "may" else "thao tác"), clip=z["code"],
                             **{"in": z["a"], "out": z["b"]}, note=z["why"], score=z["score"]))
    for z in can:
        segs_out.append(dict(part="Cận - " + ("máy" if z["kind"] == "may" else "thao tác"), clip=z["code"],
                             **{"in": z["a"], "out": z["b"]}, note=z["why"], score=z["score"]))
    if action:
        segs_out.append(dict(part="Hành động", clip=action["code"], **{"in": action["a"], "out": action["b"]},
                             note=action["why"]))
    else:
        notes.append("không thấy cảnh hành động (chạy/vươn) đủ dài")
    segs_out.append(dict(part="Kết - bước ra", clip=main, **{"in": exit_[0], "out": exit_[1]}, note="đang bước ra"))
    # kẹp in/out trong clip
    for s in segs_out:
        D = durs[s["clip"]]
        s["in"] = round(max(0.0, s["in"]), 2); s["out"] = round(min(D - 0.03, s["out"]), 2)
    total = sum(s["out"] - s["in"] for s in segs_out)
    if total < MIN_TOTAL:
        notes.append(f"tổng {total:.1f}s < 20s — thiếu cảnh, cần analyze thêm clip hoặc nới cảnh")
    e = dict(name=cls["name"], folder=folder, auto=True, notes=notes, segments=segs_out)
    p = os.path.join(c.out, "edl", f"{cls['name']}.auto.json")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    json.dump(e, open(p, "w"), ensure_ascii=False, indent=1)
    return p, total, len(segs_out), notes


# ---------------------------------------------------------------- review sheet
def review_sheet(c, e_path, out_path):
    """1 ảnh / video: mỗi cảnh 3 khung (vào, giữa, ra) từ thumbnail analyze; không cần render."""
    from PIL import Image, ImageDraw, ImageFont
    e = json.load(open(e_path))
    try:
        f = ImageFont.truetype("/usr/share/fonts/truetype/lato/Lato-Bold.ttf", 13)
    except Exception:
        f = ImageFont.load_default()
    TW, TH, COLS = 90, 160, 12  # 4 cảnh / hàng
    tiles = []
    tl = 0.0
    for i, s in enumerate(e["segments"]):
        th = thumbs(c.work, s["clip"])
        for j, tt in enumerate([s["in"] + 0.05, (s["in"] + s["out"]) / 2, s["out"] - 0.05]):
            p = nearest_thumb(th, tt)
            lab = f"{i} {tl:.1f}s {s['clip']}" if j == 0 else (f"{s['out'] - s['in']:.1f}s" if j == 2 else "")
            tiles.append((p, lab))
        tl += s["out"] - s["in"]
    rows = (len(tiles) + COLS - 1) // COLS
    im = Image.new("RGB", (COLS * TW + 6 * (COLS // 3), rows * TH), (40, 40, 40))
    d = ImageDraw.Draw(im)
    for k, (p, lab) in enumerate(tiles):
        col = k % COLS
        x = col * TW + 6 * (col // 3); y = (k // COLS) * TH
        if p:
            im.paste(Image.open(p).convert("RGB").resize((TW, TH)), (x, y))
        else:
            d.rectangle([x, y, x + TW - 1, y + TH - 1], outline=(200, 0, 0))
        if lab:
            d.rectangle([x, y, x + TW, y + 15], fill=(0, 0, 0)); d.text((x + 2, y + 1), lab, fill=(255, 80, 80), font=f)
    im.save(out_path, quality=80)
    return out_path
