# _editcatalogue_tools — harness dựng video catalogue

Công cụ đi kèm skill **editcatalogue**. Claude (hoặc người trong team) chạy các lệnh này thay vì viết lại script mỗi lần.

Yêu cầu: `ffmpeg`, `ffprobe`, `python3` với `numpy`, `opencv-python-headless`, `pillow`.
Cài nếu thiếu: `pip install numpy opencv-python-headless pillow`

## Cấu trúc folder batch

```
<BATCH>/                     ← --root
  Video 1/  *.MP4            ← mỗi folder = 1 SP
  video 2/  *.MP4
  ...
  _editcatalogue/
    edl/<tên SP>.json        ← EDL (Claude/người dựng viết)
    <tên SP>_catalogue_1080x1920_60p<_vN>.mp4   ← output
    timeline_<tên SP><_vN>.md
    _review/                 ← contact sheet, strip, QC
    _work/                   ← dữ liệu tạm (manifest, keyframe, phân tích, đoạn render) — xoá được khi xong lô
```

## Quy trình nhanh cho lô nhiều video (khuyến nghị)

Đặt biến: `EC="python3 <đường dẫn>/ec.py --root <BATCH>"`

| Bước | Lệnh | Ghi chú |
|---|---|---|
| 1 | `$EC init` | Quét footage |
| 2 | `$EC batch prep` | Lặp tới khi in `DONE`. Tự làm: keyframe → phân loại clip (toàn/bán/cận) → analyze đúng các cửa sổ cần → đề xuất EDL `edl/<sp>.auto.json` → 1 ảnh duyệt `_review/review_<sp>.jpg` mỗi video |
| 3 | Xem ảnh duyệt | Mỗi cảnh 3 khung (vào/giữa/ra). Dòng `!` trong output là điểm cần kiểm tra. Sửa in/out trong `edl/<sp>.auto.json` nếu cần, rồi `$EC review edl/<sp>.auto.json` để xem lại |
| 4 | `$EC approve <sp> [<sp2> …]` | Chép `.auto.json` → `edl/<sp>.json` (approved) |
| 5 | `$EC batch render --suffix _v1` | Lặp tới khi `DONE`. Render mọi EDL đã duyệt + nối + QC |

Tên `<sp>` = tên folder SP viết thường, khoảng trắng thành `_` (vd `Video 1` → `video_1`).
Chỉ làm vài SP: thêm tên folder sau lệnh, vd `$EC batch prep "Video 1" "Video 2"`.

Lệnh lẻ: `$EC classify`, `$EC auto-edl`, `$EC review <edl>`.

### auto-edl chọn cảnh thế nào
- Clip toàn thân chính = clip toàn thân dài nhất. Lúc vào/ra dò từ khung trống. Vùng xoay dò từ bề ngang dáng người (nghiêng = hẹp).
- Xoay: 3 lần xoay liên tiếp; in = bắt đầu xoay + 0.22s, out = dừng + 0.5s (không chồng lần xoay sau).
- Bán/cận: đoạn đang thao tác (chuyển động liên tục 0.6–2.4s, dài hơn thì lấy 2.2s mạnh nhất) hoặc đoạn máy pan/tilt/zoom mượt ≥1s; trừ điểm nếu sát cuối clip bán thân (hay lộ đèn).
- Ưu tiên 2 cảnh bán thân + mỗi clip cận 1 cảnh, tối đa 2 cảnh/clip, không trùng; tổng ~24s.
- Hành động = đoạn chuyển động mạnh nhất ≥1.8s ở clip bán/toàn (chạy tại chỗ, vươn tay).
- Không tự biết mặt trước/sau hay biểu cảm → luôn xem ảnh duyệt trước khi approve.

## Quy trình thủ công (từng bước)

Đặt biến cho gọn: `EC="python3 <đường dẫn>/ec.py --root <BATCH>"`

| Bước | Lệnh | Ghi chú |
|---|---|---|
| 1 | `$EC init` | Quét footage, báo fps/độ phân giải, cảnh báo nếu <60fps hoặc quay ngang |
| 2 | `$EC keyframes` | Lặp tới khi in `DONE` |
| 3 | `$EC sheets` | Contact sheet keyframe từng SP trong `_review/kf_*` → xem để xếp loại cảnh |
| 4 | `$EC analyze "Video 1/C0373:0-7,20-34,38-45.5" "Video 1/C0381" …` | Hoặc `--plan plan.txt` (mỗi dòng 1 target). Lặp tới khi `DONE` |
| 5a | `$EC activity C0373 20 34` | Clip tripod: biểu đồ chuyển động của mẫu + gợi ý in/out cho đoạn xoay |
| 5b | `$EC summary C0381 C0379` | Chuyển động máy pan/tilt/zoom + jitter |
| 5c | `$EC strip ten_strip C0381:0:5 C0379:0:7` | Thumbnail 0.27s để chọn đúng in/out thao tác và biểu cảm |
| 6 | Viết `_editcatalogue/edl/<tên SP>.json` | Xem mẫu bên dưới |
| 7 | `$EC render edl/<tên SP>.json` | Lặp tới khi `DONE` |
| 8 | `$EC assemble edl/<tên SP>.json --suffix _v1` | Không ghi đè file cũ trừ khi `--force` |
| 9 | `$EC qc edl/<tên SP>.json --suffix _v1` | Kiểm tra thông số, frame đen, ảnh QC, timeline .md |
| – | `$EC status` | Tình trạng toàn batch |

Mọi bước nặng đều **idempotent + giới hạn thời gian** (`--budget`, mặc định 165s): chạy lại lệnh là làm tiếp phần còn thiếu.

## Mẫu EDL

```json
{
  "name": "tee_den_do",
  "folder": "Video 1",
  "segments": [
    {"part": "Bước vào",           "clip": "C0373", "in": 2.2,   "out": 3.9,  "note": "chỉ đoạn đang đi"},
    {"part": "Xoay trước→nghiêng", "clip": "C0373", "in": 23.35, "out": 24.8, "note": "vào giữa xoay + nghỉ 0.5s"},
    {"part": "Cận logo - vuốt",    "clip": "C0381", "in": 1.8,   "out": 3.0}
  ]
}
```

- `clip`: mã clip (C0373) hoặc `Folder/C0373` nếu lấy từ folder khác.
- `in`/`out`: giây trong clip gốc. Tổng 20–25s.

## Thông số cố định trong code

- 1080×1920, 60p (retime 59.94→60 bằng `setpts`, không chèn frame), H.264 High ~40Mbps (max 44M), không audio.
- Footage dọc 4K được scale; footage ngang chưa hỗ trợ crop tự động (lệnh `init` sẽ cảnh báo).

## Quy tắc dựng (tóm tắt từ skill)

1. Bước vào → 3 lần xoay (mỗi đoạn vào giữa động tác ~0.2s, kết thúc sau khi đứng yên 0.5s) → bán thân trước/sau có thao tác → cận chi tiết đang thao tác (1–2.5s/cảnh) → chạy tại chỗ/vươn tay → bước ra.
2. Chỉ lấy đoạn đang thao tác hoặc máy đang chuyển động; bỏ đoạn nghỉ trước/sau.
3. Nhiều cảnh nhất có thể (15–16), không trùng đoạn; biểu cảm tự nhiên.
