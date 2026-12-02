# Picture Lock (Mốc 3, giai đoạn 1)

Quy trình: AI dựng phim → người dùng chỉnh footage tự do trong Premiere → **Picture Lock** → (sau này) phân tích footage → SFX theo hành động hình ảnh.
Giai đoạn này chỉ làm Picture Lock. Không phân tích footage mới, không tạo SFX, không chèn audio, không đổi pipeline 13 bước.

## Căn cứ thực nghiệm (probe T01-T18 trên Premiere Pro 25.1 thật, bản sao project)

| Câu hỏi | Kết quả đo được |
|---|---|
| `nodeId` duy nhất? | Có: duy nhất trên mọi snapshot (55-62 clip) |
| Giữ qua Move, Trim, đổi track, Undo | Có (T01-T03, T11, T12) |
| Giữ qua Save/Reopen, khởi động lại Premiere | Có: 60/60 clip giữ nodeId (T13, T14; tiến trình Premiere khác nhau). `sequenceID` cũng giữ nguyên |
| Duplicate (Alt-drag, Copy/Paste) | Bản sao có nodeId mới, bản gốc giữ id; **tên bản sao giống hệt bản gốc** (T04, T05) |
| Split | Một mảnh giữ id gốc, mảnh kia id mới (T06) |
| Hai clip cùng file cùng In/Out | Có id khác nhau; chỉ dựa chữ ký file+In/Out thì **AMBIGUOUS** (T07) |
| Replace footage | Premiere **tái sử dụng nodeId** khi thay tại chỗ (cùng id, khác file) (T17): id một mình không đủ định danh |
| Speed | `getSpeed()` đọc đúng 0,5; nhưng In/Out và độ dài timeline **không đổi** khi đổi speed (T09): speed phải nằm riêng trong fingerprint |
| Reverse | `isSpeedReversed()` đọc đúng (T10); trong API cũng thấy In/Out đổi |
| Nhiều thay đổi cùng lúc | Tính đủ từng clip (T18: 60 → 62 clip, 0 AMBIGUOUS) |

Hệ quả thiết kế: **fingerprint không dựa vào nodeId** (nodeId, tên, màu nhãn không đổi fingerprint); nodeId chỉ dùng để *giải thích* thay đổi của từng clip. Dù nodeId bền trong các test, nó bị tái sử dụng khi Replace và trùng chữ ký khi duplicate, nên không được làm khóa của bản khóa.

## Khảo sát clip đặc biệt (đọc thật, chỉ đọc, 57 clip)
- Mọi clip chỉ có hai component: `Opacity` và `Motion` (Position, Scale, Rotation, Anchor, Crop...). Không có keyframe. `getValue()`, `isTimeVarying()`, `getKeys()` đều chạy.
- `Track.isMuted()`, `isLocked()`, `transitions.numItems`, `isAdjustmentLayer()`, `projectItem.isSequence()` đọc được.
- Chưa có mẫu nested sequence, time remapping có keyframe, transition, effect hay multicam trong project thật; các quy tắc chặn bên dưới được kiểm bằng test offline, **chưa quan sát trên Premiere thật**.
- Freeze frame và multicam không có cờ riêng trong API: chỉ phát hiện nếu chúng xuất hiện dưới dạng component lạ, property có keyframe hoặc nested sequence.

## Thiết kế

**Panel** (`anm-premiere-panel/jsx/premiere.jsx`): thêm lệnh chỉ-đọc `readTimeline` (chạy qua Bridge hiện có, không có Bridge thứ hai). Từ chối nếu project đang mở khác `allow_project` hoặc sequence khác `expect_sequence_id`. Mỗi trường không đọc được trả `{"_err": ...}`.

**Backend** `backend/app/picturelock/`:
- `fingerprint.py`: chuẩn hóa thời gian theo ticks/timebase (vị trí timeline → số khung hình của sequence bằng phép chia nguyên chính xác, hỗ trợ 24000/1001, 30000/1001, 60000/1001; ngoài lưới khung hình giữ ticks chính xác), canonical JSON, SHA-256.
- `readback.py`: đọc từng trang (một track mỗi lần) qua Bridge, kiểm tra đủ clip, đối chiếu số clip Premiere báo với số đọc được.
- `snapshot.py`: chuẩn hóa clip, phát hiện **blockers**, audio inventory.
- `analysis_link.py`: liên kết phân tích hiện có theo file nguồn và vùng In/Out (`ANALYSIS_AVAILABLE`, `ANALYSIS_UNVERIFIED`, `NEEDS_ANALYSIS`). Không phân tích gì.
- `store.py`: `<project>/premiere/picture_lock/lock_v0001.json ...` ghi một lần rồi chuyển read-only; `current.json` trỏ bản đang hiệu lực (atomic); `attempts.jsonl`; `last_check.json`. Kiểm tra toàn vẹn khi đọc (sha256 và fingerprint tái tạo từ clip).
- `verify.py`: `verify_locked(lock, current, ...)` → `VALID` / `CHANGED` / `UNVERIFIABLE`.
- `service.py`: Lock, Check Timeline, Re-lock, `verify_current` (cho SFX sau này), `status`.
- `matching.py`, `changes.py`: matcher chuyển từ `tools/premiere_probe` về đây làm bản duy nhất; probe giữ import qua shim.
- API: `GET /projects/{id}/picture-lock`, `POST .../lock`, `.../check`, `.../relock` (`{"allow_target_change": bool}`).

**Giao diện**: thẻ "Picture Lock" trong trang Kế hoạch dựng. Không polling; chỉ đọc Premiere khi bấm nút.

### Fingerprint
- **Gồm**: file nguồn chuẩn hóa, source In/Out (đưa về lưới khung hình, xem bên dưới), timeline start/end (khung hình sequence), track, speed, reverse, disabled, loại clip (footage/adjustment layer), trạng thái output của video track có clip, FPS và kích thước sequence, giá trị Opacity/Motion (làm tròn 4 chữ số, không keyframe).
- **Không gồm**: nodeId, tên clip, màu nhãn, Voice và mọi audio, marker, thời điểm khóa, dữ liệu phân tích AI.
- Clip trùng nhau được giữ nguyên (không gộp). Thứ tự Premiere liệt kê clip không ảnh hưởng.

### Chuẩn hóa thời gian (fingerprint schema 2)
- **Timeline start/end:** số khung hình của sequence (ticks / timebase, chia nguyên chính xác); ngoài lưới thì giữ ticks chính xác.
- **Source In/Out:** Premiere làm tròn lại điểm nguồn vài tick sau một lần sửa rồi Undo (đo được: 8.467.200 ticks = 0,001 khung, clip `000f4261`). Vì vậy mỗi điểm nguồn được đưa về lưới khung hình mà nó thuộc về trước khi so sánh:
  1. lưới của **frame rate nguồn** khi xác minh được (`getFootageInterpretation().frameRate`, khớp với tốc độ chuẩn như 30000/1001);
  2. lưới của **frame rate sequence** (app và người dùng cắt theo khung sequence, nên footage 25 hoặc 59,94 fps thường nằm lệch nửa khung so với lưới nguồn).
  Điểm cách một điểm lưới không quá **1/50 khung** thì thành điểm lưới đó; xa hơn thì giữ ticks chính xác. Dung sai tính theo khung của chính lưới đó, không phải số ms cố định, nên mọi thay đổi từ **một khung** trở lên (và từ 0,02 khung trở lên) vẫn đổi fingerprint. Chỉ dùng số nguyên, không có số thực nào quyết định kết quả.
  Không đọc được frame rate nguồn thì chỉ dùng lưới sequence (nhiễu trên lưới nguồn khi đó vẫn bị báo, tức là lệch về phía an toàn). Số clip như vậy được ghi trong bản khóa (`clips_source_rate_unverified`).
- **Phiên bản:** schema 1 (ticks chính xác) vẫn kiểm tra toàn vẹn được bằng chính schema của nó nhưng **không bao giờ được so với schema 2**; Check trả `UNVERIFIABLE` (`fingerprint_schema`) và hướng dẫn Re-lock. Dữ liệu thật: 110 điểm In/Out của 57 clip, 92 điểm nằm trên lưới nguồn trong 0,0015 khung, 18 điểm lệch nửa khung so với lưới nguồn (cắt theo khung sequence).

### Khi nào từ chối khóa (mặc định, chưa có cơ chế bỏ qua)
Mất kết nối/timeout/panel cũ; sai project hoặc sequence; thiếu clip hoặc số clip không khớp số Premiere báo; sequence đổi giữa chừng khi đọc; timeline không có clip video; clip có component ngoài Opacity/Motion (hiệu ứng, Lumetri, Time Remapping); property có keyframe; nested sequence; transition trên track video; trường hình ảnh hoặc trạng thái track không đọc được. Mỗi lỗi hiển thị nguyên nhân cụ thể, kèm clip nếu có.

### `verify_locked` cho SFX về sau
SFX phải gọi `PictureLockService.verify_current(project_id)` (đọc Premiere lại rồi so với bản khóa) hoặc `verify_locked(lock, current)` với một lần đọc hợp lệ, và **từ chối nếu kết quả không phải `VALID`**. Không dùng nhãn "Locked" trên giao diện làm căn cứ.

## Giới hạn chưa hỗ trợ
- Hiệu ứng ngoài Opacity/Motion, keyframe, transition, nested sequence, time remapping: chặn khóa (không xác minh được), chưa có đường bỏ qua.
- Trạng thái output (con mắt) của video track đọc bằng `Track.isMuted()`; **chưa xác nhận trên Premiere thật** rằng nó theo biểu tượng con mắt. Xem bước kiểm thử bên dưới.
- Freeze frame, multicam: không có cờ riêng.
- Audio chỉ được liệt kê (để tránh ghi đè Voice sau này), không nằm trong fingerprint.
- Footage chưa phân tích vẫn được khóa với `NEEDS_ANALYSIS`.

## Kiểm thử trên Premiere thật
1. `anm-premiere-panel\install.ps1` rồi khởi động lại Premiere (hoặc đóng và mở lại panel) để panel có lệnh `readTimeline`. Nếu quên, app báo "panel cũ".
2. Mở bản sao project và sequence đã chỉnh. Trong app: Kế hoạch dựng → Picture Lock. Kỳ vọng: Locked, số clip khớp Timeline.
3. Check Timeline → khớp. Đổi tên clip, đổi màu nhãn, di chuyển Voice, thêm clip audio → Check vẫn khớp.
4. Move một clip → Timeline đã thay đổi; Ctrl+Z → Check khớp lại.
5. **Tắt biểu tượng con mắt của V2** (nếu V2 có clip) → Check phải báo thay đổi; bật lại → khớp. Nếu không phản ứng, `Track.isMuted()` không theo con mắt: báo lại để sửa.
6. Thêm Lumetri vào một clip, hoặc keyframe Scale, hoặc transition → Check báo không xác minh được (UNVERIFIABLE) và Re-lock bị từ chối kèm tên clip.
7. Đóng panel hoặc thoát Premiere rồi Check → không xác minh được (UNVERIFIABLE), trạng thái không giả "đã khớp".
8. Re-lock sau khi sửa → phiên bản v2, v1 giữ nguyên trong `premiere\picture_lock\`.
