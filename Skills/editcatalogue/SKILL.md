---
name: "editcatalogue"
description: "Dựng video catalogue/listing dọc 9:16 cho Coolmate từ footage gốc theo video ref: bước vào, xoay toàn thân, bán thân, cận chi tiết đang thao tác, bước ra; mặc định không nhạc."
---

# editcatalogue — Dựng video catalogue theo ref

Dùng khi Trường đưa folder footage gốc (nền trắng/xám seamless, 1 mẫu, mỗi folder 1 SP) và cần cắt thành video catalogue/listing. Giao tiếp tiếng Việt, ngắn gọn; thuật ngữ production giữ tiếng Anh.

Quy tắc đã chốt sau test 4 video ngày 01/12/2026 (bản v4 được Trường duyệt là "tự nhiên hơn nhiều").

## 1. Thông số output (mặc định)
- 1080×1920 (9:16), 60fps, H.264 High, ~40Mbps (maxrate 44M, bufsize 80M), yuv420p
- Dài 20–25s, cắt cứng, không transition
- **Không nhạc, không audio track.** Chỉ thêm nhạc khi Trường yêu cầu: ưu tiên bài anh thả vào folder (có license, ~120–130 BPM), cắt khớp beat; không tải nhạc từ web; nếu buộc phải tự tạo beat bằng code thì báo rõ là nhạc test.
- Tên file: `<tên SP>_catalogue_1080x1920_60p.mp4`. Khi anh xin "thêm 1 phiên bản" thì thêm `_v2`, `_v3`… và **không ghi đè bản cũ**.
- Nếu anh cần: xuất thêm FCPXML/EDL để mở trong Premiere chỉnh tiếp.

## 2. Cấu trúc
| Phần | Nội dung | Quy tắc cắt |
|---|---|---|
| 1. Bước vào | Toàn thân, mẫu bước vào giữa khung | Chỉ đoạn đang đi (~1.3–1.7s), bỏ nền trống trước và đứng yên sau |
| 2. Xoay | Trước→nghiêng, nghiêng→sau, sau→nghiêng bên kia (3 lần xoay) | Mỗi đoạn **bắt đầu khi mẫu đã xoay được ~0.2–0.25s** (cắt vào giữa động tác; nếu bắt đầu từ tư thế đứng yên giống cuối cảnh trước sẽ bị giật hình), **kết thúc sau khi đứng yên ~0.5s** |
| 3. Bán thân | Trước (zoom out, có thể kèm quay ra sau), rồi mặt sau có thao tác (kéo giãn thân/vai/gấu, vươn tay, chỉnh cổ) | Chỉ đoạn đang chuyển động |
| 4. Cận + bán xen kẽ | Chi tiết theo từng SP: logo, chữ in, vai, tay áo/tag, gấu, khoá kéo, bo tay, túi; xen bán cận mặt có thao tác (chạm/kéo cổ áo, kéo dây vai, kéo khoá) | Chỉ đoạn đang thao tác liên tục, ~1–2.5s/cảnh |
| 5. Hành động | Chạy tại chỗ (luôn lấy nếu có vì là hành động), hoặc vươn tay/giơ tay | ~2s đoạn đang chạy/vươn |
| 6. Kết | Toàn thân, mẫu bước ra | Chỉ đoạn đang bước ra (~1s) |

Mục tiêu 15–16 cảnh/video. Lấy **càng nhiều cảnh càng tốt nhưng không trùng đoạn**: 2 đoạn khác nhau trong cùng 1 clip được phép nếu là 2 thao tác khác nhau. Chi tiết cận theo đặc điểm từng SP, không áp cứng danh sách. Mặt sau có in/thêu thì nên có cảnh cận in lưng (zoom/tilt).

## 3. Quy tắc chọn đoạn
- **Chỉ lấy đoạn đang thao tác** (vuốt chất liệu, kéo giãn, kéo khoá, chỉnh tay áo, chạy, vươn) hoặc **máy đang chuyển động mượt** (pan/tilt/zoom). Bỏ đoạn nghỉ trước khi bắt đầu và sau khi thao tác xong.
- Không lấy đuôi động tác rồi cắt; lấy phần đang diễn ra liên tục.
- Biểu cảm mặt tự nhiên: tránh nhắm mắt, nhìn lệch vô hồn, đang nói; ưu tiên lúc nhìn máy hoặc nhìn theo động tác.
- Loại: máy rung/giật, mất nét, lộ đèn/chân đèn/ngoài set (hay gặp ở cuối các clip vươn tay), tay che logo quá lâu.
- Cảnh tĩnh không thao tác chỉ dùng cho chi tiết SP quan trọng và để ngắn (~1s).
- Không dùng lại cùng một đoạn footage 2 lần.

## 4. Harness — LUÔN dùng, không tự viết lại script
Harness đi kèm skill trong thư mục `scripts/` của skill này: `ec.py` (lệnh chính), `ec_auto.py` (tự đề xuất EDL), `ec_color.py` (chỉnh màu theo ref, chỉ dùng khi anh yêu cầu), `README.md`. Đường dẫn = base directory của skill khi được load + `/scripts/`.

### Cài harness vào folder lô (đầu mỗi lô)
1. Folder lô (`<BATCH>`) phải được connect trên máy anh (+ → Add folder). Trong device_bash nó nằm ở `$HOME/mnt/<tên folder>`.
2. Kiểm tra `<BATCH>/_editcatalogue_tools/ec.py` đã có chưa, và có trùng bản trong `scripts/` không (so `md5sum` từng file với bản trong skill).
3. Chưa có hoặc khác: đọc 4 file trong `scripts/`, ghi ra `/mnt/user-data/outputs/_editcatalogue_tools/` (Write hoặc `cp` trong Bash), rồi `device_commit_files` vào `<BATCH>/_editcatalogue_tools/` (đường dẫn trên máy anh, lấy từ get_device_info/device_list_dir). Ghi đè bản cũ là được, không cần xoá.
4. Trong device_bash kiểm tra `ffmpeg`, `python3 -c "import numpy, cv2, PIL"`; thiếu thì `pip install numpy opencv-python-headless pillow`.
5. Nếu sửa harness trong lúc làm (lỗi, thiếu tính năng): sửa bản trong `<BATCH>/_editcatalogue_tools/`, báo anh, và nhắc anh cập nhật lại skill zip để lần sau có bản sửa.

### Luồng nhanh cho lô nhiều video (mặc định — tiết kiệm token)
Trong device_bash: `EC="python3 <path>/ec.py --root '<BATCH>'"`.
1. `$EC init` → `$EC batch prep` (lặp tới `DONE`; output ngắn, chỉ đọc dòng `!`). Harness tự: keyframe → phân loại clip → analyze đúng cửa sổ cần → `edl/<sp>.auto.json` + 1 ảnh `_review/review_<sp>.jpg`/video.
2. Mỗi video chỉ stage và xem **1 ảnh duyệt** `review_<sp>.jpg` (3 khung/cảnh). Kiểm tra: thứ tự xoay trước→nghiêng→sau→nghiêng, bán thân trước/sau, thao tác đang diễn ra, biểu cảm, lộ đèn. Không xem contact sheet/strip trừ khi ảnh duyệt có vấn đề hoặc output có dòng `!`.
3. Sửa trực tiếp in/out trong `edl/<sp>.auto.json` khi cần (dùng `strip` chỉ cho đúng cảnh nghi ngờ) → `$EC review edl/<sp>.auto.json` nếu sửa nhiều.
4. `$EC approve <sp> …` → `$EC batch render --suffix _vN` (lặp tới `DONE`) → chỉ xem `QC_<sp>_vN.jpg` nếu ảnh duyệt có điểm chưa chắc.
5. Quy tắc tiết kiệm: mỗi lô một chat mới; không in log dài; không đọc lại file đã biết nội dung; báo kết quả gọn theo từng video.

### Luồng thủ công (khi auto-edl sai nhiều hoặc footage quay khác shot list)
Trong device_bash: `EC="python3 <path>/ec.py --root '<BATCH>'"` rồi:
1. `$EC init` → đọc cảnh báo fps/quay ngang.
2. `$EC keyframes` (lặp tới `DONE`) → `$EC sheets` → stage `_review/kf_*.jpg` và xem để xếp loại cảnh.
3. `$EC analyze "<Folder>/<Clip>:a-b,c-d" <Clip> …` (lặp tới `DONE`) cho cửa sổ ứng viên: clip toàn thân (bước vào, xoay, bước ra) + các clip bán/cận/chạy dự định dùng.
4. `$EC activity <Clip> t0 t1` → gợi ý in/out đoạn xoay (in = bắt đầu xoay +0.22s, out = dừng +0.5s); `$EC summary <Clip>…` → chuyển động máy; `$EC strip <tên> Clip:t0:t1 …` → stage và xem để chọn đúng đoạn đang thao tác + biểu cảm.
5. Viết `_editcatalogue/edl/<tên SP>.json` (`name`, `folder`, `segments[{part, clip, in, out, note}]`).
6. `$EC render edl/<tên>.json` (lặp tới `DONE`) → `$EC assemble edl/<tên>.json --suffix _vN` → `$EC qc edl/<tên>.json --suffix _vN` → stage `_review/QC_<tên>_vN.jpg` và xem.
7. `$EC status` để xem tình trạng cả batch (tiếp tục được giữa các phiên vì dữ liệu nằm trong `_editcatalogue/_work/`).

Sửa EDL → chỉ các đoạn đổi in/out bị render lại (tên đoạn gắn theo in/out). `assemble` không ghi đè file cũ trừ khi `--force`. Nếu harness lỗi hoặc thiếu tính năng (vd. footage ngang cần crop): sửa `ec.py` tại chỗ và báo anh, không viết script rời.

Mục dưới đây mô tả các thuật toán đã được code trong `ec.py`/`ec_auto.py` — dùng để hiểu/sửa harness.

## 4b. Quy trình kỹ thuật (đã code trong ec.py)
Làm trên máy Trường qua device_bash (ffmpeg/ffprobe/Python/OpenCV/PIL; thiếu thì `pip install opencv-python-headless numpy pillow`). Footage folder phải được connect; nếu tên folder có dấu cách thừa thì không xin quyền từ xa được → nhờ anh bấm + → Add folder. Dữ liệu làm việc nằm trong `<BATCH>/_editcatalogue/_work/`; output và ảnh review trong `<BATCH>/_editcatalogue/`.

### Lưu ý môi trường (quan trọng)
- **Tiến trình nền bị kill khi mỗi lệnh device_bash kết thúc** (nohup/tmux đều không sống). Việc nặng phải chia job nhỏ, idempotent (bỏ qua job đã có output, ghi file `.tmp` rồi rename), chạy song song trong `timeout 170` mỗi lệnh, gọi lặp lại đến khi đủ.
- VM 4 nhân, không hardware decode. Footage Sony XAVC HS: HEVC 4K 10-bit 4:2:2, 59.94fps, rotate 270 (ffmpeg tự xoay thành dọc 2160×3840), GOP 1s. Giải mã toàn frame chậm ~7–8× thời gian thực → chỉ giải mã full-frame các cửa sổ ứng viên.
- Footage ngang (nếu có lô khác): crop 9:16 theo vị trí mẫu thay vì scale.
- Gợi ý tăng tốc lô lớn: nhờ team bật ghi proxy trên máy Sony (thư mục Sub) để phân tích trên proxy.

### Bước 1 — Thông số, ref, keyframe
- ffprobe từng file (duration, fps, codec, rotate). Nếu footage <60fps: báo anh rằng xuất 60fps chỉ là nhân frame, hỏi giữ 60 hay theo fps gốc.
- Nếu có video ref mới: scene detect (`select='gt(scene,0.25)',showinfo`) + contact sheet để đối chiếu cấu trúc.
- Trích keyframe nhanh: `ffmpeg -skip_frame nokey -i f -vsync 0 -vf scale=270:480 -frame_pts 1 …` (song song 4 job) → contact sheet theo folder (9 cột, label `clip giây`) → xem bằng mắt để xếp loại: toàn/bán/cận, trước/sau/nghiêng, thao tác gì, bước vào/ra, chạy.

### Bước 2 — Phân tích cửa sổ ứng viên (30fps)
Clip toàn thân: cửa sổ bước vào (~0–7s), cửa sổ xoay, cửa sổ bước ra; clip ngắn: cả clip. Chia job ≤6s:
- `ffmpeg -ss S -t D -i f -vf fps=30,scale=144:256,format=gray -f rawvideo -` → Python:
  - lưu thumbnail mỗi 8 frame (~0.27s) để xem chi tiết thao tác và biểu cảm;
  - `goodFeaturesToTrack` + `calcOpticalFlowPyrLK` → `estimateAffinePartial2D` → dx, dy, scale mỗi frame → phân loại theo cửa sổ ~0.5–1s: pan (|dx| ổn định), tilt (|dy|), zoom in/out (scale nhất quán), tĩnh; jitter = độ lệch chuẩn đạo hàm dx, dy. Lưu ý: tay mẫu lướt qua hoặc mẫu chạy cũng làm jitter cao, phải kết hợp xem frame.
- Clip toàn thân quay tripod: dùng **độ khác biệt giữa các thumbnail liên tiếp** để biết lúc mẫu bắt đầu xoay và lúc đứng yên → điểm vào = bắt đầu xoay + 0.2–0.25s, điểm ra = bắt đầu đứng yên + 0.5s.
- Ghép strip thumbnail từng clip (12 cột, label thời gian), stage về và xem để chọn đúng in/out của thao tác và biểu cảm.

### Bước 3 — EDL
Ghi `edl.json`: phần, clip, src_in, src_out, frames = round((out−in)×60), ghi chú. Kiểm tra tổng 20–25s và src_out < duration clip.

### Bước 4 — Render
- Mỗi đoạn: `ffmpeg -ss in -t (n/59.94+0.3) -i f -an -vf "setpts=N/60/TB,scale=1080:1920:flags=lanczos,format=yuv420p,setsar=1" -r 60 -frames:v n -c:v libx264 -profile:v high -preset medium -b:v 40M -maxrate 44M -bufsize 80M -g 60` (3 job song song, idempotent).
  - **Dùng setpts retime 59.94→60, không dùng filter fps** (fps chèn frame trùng gây giật).
- Nối: concat demuxer `-c copy -movflags +faststart`.
- Nếu có nhạc: thêm input audio, `-c:a aac -b:a 320k`, cắt và fade out 0.5–1s cuối (cần re-encode video hoặc mux audio vào file đã concat).

### Bước 5 — QC & bàn giao
- ffprobe: 1080×1920, 60/1, ~40Mbps, 20–25s, không audio (hoặc có audio nếu có nhạc).
- Contact sheet QC (3 frame/cảnh: đầu, giữa, cuối) → tự xem: đúng thứ tự, đoạn xoay vào giữa động tác, không frame đen/đèn lộ, thao tác đang diễn ra.
- Output + `timeline.md` (TL in, phần, clip, src in–out, ghi chú) vào `_editcatalogue/`; ảnh review vào `_editcatalogue/_review/`.
- Báo ngắn: file, số cảnh, độ dài, cảnh mới/cảnh bỏ, điểm cần anh xem kỹ.

## 5. Làm hàng loạt
Lặp cho từng folder SP; báo tiến độ theo từng video, không đợi xong cả lô. Thời gian tham khảo: ~73 phút cho 4 video lần đầu (phân tích chiếm phần lớn); cắt lại trên dữ liệu đã phân tích ~15–20 phút.

## 6. Giới hạn cần nói rõ
- Không color grade sâu; chỉ cân nhẹ nếu các clip lệch màu.
- Nhãn cảnh và đánh giá biểu cảm do Claude xem thumbnail, có thể sai — anh duyệt QC trước khi giao lô lớn.