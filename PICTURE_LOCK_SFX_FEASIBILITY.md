# Khảo sát khả thi: Picture Lock và SFX MVP (2026-11-18)

Chỉ khảo sát. Không sửa runtime, không tạo module/skill, không đổi pipeline 13 bước.

**Nhãn bằng chứng**
- **[V]** Đã xác minh: đọc code trong repo, hoặc đọc trực tiếp các file `.prproj` thật của dự án (ANM-29-k1, Premiere Pro 2025).
- **[D]** API có theo hiểu biết về tài liệu ExtendScript của Adobe (hoặc Adobe tự dùng trong panel đi kèm Premiere) nhưng **chưa thử** ở đây. Tôi không tra lại tài liệu online và Premiere đang tắt nên không gọi API được.
- **[T]** Giả định, phải thử thật trong Premiere.

---

## 1. Định danh clip instance: kết luận quan trọng nhất

### 1.1 Bằng chứng từ code hiện tại [V]
- Backend chỉ nói chuyện với Premiere qua `bridge.request(cmd, args)` ([bridge.py](backend/app/premiere/bridge.py)). Chỉ có `buildSequence`, `getProjectInfo`, `ping` được gọi từ backend ([execute.py:311](backend/app/build/stages/execute.py#L311), [routes.py:85](backend/app/api/routes.py#L85)). `getSequenceInfo` có trong panel nhưng **backend chưa từng gọi**.
- `buildSequence` trả về `video_positions` / `audio_positions` chỉ gồm `{start, end}` của V1 và A1 ([premiere.jsx:~290](anm-premiere-panel/jsx/premiere.jsx)). **Không có ID nào của clip instance, không có sequenceID, không có track index**. `shot_id` chỉ tồn tại phía app; Premiere không giữ liên kết `shot_id` ↔ clip.
- Tìm clip vừa đặt dùng `placedAt(track, sec)`, tức là khớp theo thời điểm bắt đầu (sai số 0,02 s), không theo ID.
- Tên sequence là `"<project> - YYYYMMDD-HHMM"` ([execute.py:117](backend/app/build/stages/execute.py#L117)), độ phân giải một phút. Hai lần chạy trong cùng một phút trùng tên, và `buildSequence` tìm sequence theo tên (lấy cái cuối). Mỗi lần chạy execute tạo sequence **mới**, không ghi đè sequence người dùng đã sửa. Điều này tốt cho Human Review nhưng nghĩa là Picture Lock **phải gắn với sequenceID, không phải tên**.

### 1.2 Premiere thực sự lưu gì [V, đọc `.prproj`]
Đọc `ANM-29-k1_prj_7e57a29c0002.prproj` (gzip XML, 2,8 MB) và các bản auto-save của nó:

| Đối tượng | Định danh trong file | Ổn định? |
|---|---|---|
| MasterClip (media/project item) | `ObjectUID` (GUID) | **Có**: 128/128 UID có trong bản auto-save cũ đều còn nguyên và đúng tên ở bản mới |
| Sequence | `ObjectUID` (GUID) | **Có**: 6/6 giữ nguyên |
| Track (VideoClipTrack/AudioClipTrack) | `ObjectUID` + `Index` + `ID` | Có |
| **Clip instance trên timeline** (`VideoClipTrackItem`) | **Chỉ có `ObjectID` số nguyên cục bộ của file, không có GUID** | **Không**: so hai lần lưu của cùng project, 217 ObjectID trùng nhau nhưng chỉ 2 cái còn trỏ tới cùng clip (cùng start/end/tên). Số này bị đánh lại mỗi lần lưu |

Lưu ý khi đọc kết quả: tôi gom tất cả sequence của file (có 6 đến 10 sequence trong mỗi file) và so theo ObjectID, nên đây là bằng chứng chỉ báo, đủ để kết luận **không được dùng ObjectID trong file làm khóa**, chưa đủ để nói gì về `nodeId` trong API.

Mỗi track item trỏ tới một `SubClip` (tên + tham chiếu MasterClip) và một `Clip` (In/Out nguồn). Tức là phía file, "clip instance" chỉ nhận diện được bằng **vị trí trong track + MasterClip UID + In/Out + Start/End**.

### 1.3 API ExtendScript [D/T]
- `TrackItem.nodeId` được ghi trong tài liệu ExtendScript là chuỗi định danh của track item (read-only). Panel Frame.io đi kèm Premiere dùng `nodeId` của *project item* ([Premiere.jsx:418](file:///C:/Program%20Files/Adobe/Adobe%20Premiere%20Pro%202025/CEP/extensions/com.adobe.frameio/jsx/Premiere.jsx)) [V cho project item]. Với **track item** là [D]. Chưa biết: `nodeId` của track item có ổn định qua các thao tác ở mục 2 không. Phải thử, và vì file `.prproj` không có GUID cho track item nên tôi nghiêng về **nó là ID của phiên làm việc, không bền qua đóng/mở project** [T].
- `ProjectItem.nodeId`, `Sequence.sequenceID`, `Track.id` là [D]. `sequenceID` khớp với `Sequence ObjectUID` trong file là giả định hợp lý [T].
- `TrackItem.name` đọc/ghi được [D]. Nếu ghi được và sống sót qua lưu/mở thì là một cách gắn nhãn clip (mục 1.5) [T].

### 1.4 Thao tác làm mất hoặc đổi định danh (dự kiến, phải thử)
| Thao tác | `file+In/Out` | `nodeId` (nếu có) | Ghi chú |
|---|---|---|---|
| Di chuyển clip | đổi start/end, In/Out giữ | [T] nhiều khả năng giữ | |
| Đổi source In/Out (trim) | đổi | [T] giữ | Đây là trường hợp cần phân biệt "cùng clip, đã trim" với "clip khác" |
| Đổi track | giữ | [T] giữ | |
| Copy/paste, duplicate | **trùng hệt bản gốc** | [T] bản sao có ID mới | Hai clip y hệt nhau: không thể biết cái nào là "gốc" nếu chỉ dựa trên nội dung |
| Lưu rồi mở lại project | giữ | [T] **có thể đổi** (file không có GUID) | |
| Đóng/mở app (Wildlife AI Editor) | không liên quan | không liên quan | App chỉ cần đọc lại timeline; ID phía app (`shot_id`, `lock_clip_id`) lưu trong JSON nên bền |
| Razor/split | một clip thành hai | [T] một ID giữ, một ID mới | Anchor nằm ở nửa nào phải tính lại theo source time |
| Ripple delete, nest, replace footage | | | Có thể đổi MasterClip hoặc biến clip thành sequence lồng nhau |

### 1.5 Trường hợp khó nhất: cùng file Stock, In/Out giống hoặc gần giống
- Thực tế đã xảy ra: kế hoạch 65 shot của dự án thử có file Stock dùng 2 lần ([master_editing_plan.json](c:/Users/Admin/Downloads/Primere%20ANM/projects/prj_7e57a29c0002/plans/draft/master_editing_plan.json)); trong `.prproj` có MasterClip có tới 12 SubClip. Skill cho phép Stock dùng nhiều In/Out từ một file, nên trùng hoặc gần trùng có thể xảy ra.
- **`file + source In/Out` không phải ID duy nhất** vì copy/paste, hoặc hai lần dùng cùng một đoạn, cho tuple y hệt. Chỉ có thể dùng nó như **chữ ký khớp**, kèm vị trí timeline và thứ tự.
- Mức tin cậy khi đối chiếu clip hiện tại với bản đã khóa (đề xuất, thứ tự thử):
  1. **Cao**: khớp `nodeId` (nếu probe chứng minh bền trong phiên) **và** chữ ký (media UID/đường dẫn chuẩn hóa, In, Out) còn đúng.
  2. **Cao**: chữ ký và track và Start/End đều khớp tới mức frame.
  3. **Trung bình**: chữ ký khớp duy nhất (chỉ một ứng viên) nhưng vị trí đã đổi: coi là "đã di chuyển".
  4. **Mơ hồ**: nhiều ứng viên có cùng chữ ký, hoặc In/Out đổi và vị trí cũng đổi. **Không đoán**: đánh dấu mơ hồ và yêu cầu người dùng xác nhận.
- **Phương pháp thay thế để làm ID thật** [T]: khi App dựng sequence, ghi `shot_id` vào tên clip (ví dụ `ANM|<shot_id>|<tên gốc>`) bằng `TrackItem.name`. Tên theo copy/paste thì bản sao mang cùng nhãn, nghĩa là **phát hiện được bản trùng** (hai clip cùng `shot_id` thì không clip nào là bằng chứng chắc chắn, cần xác nhận). Nếu không ghi được tên, dùng nhãn màu hoặc marker theo vị trí, nhưng marker không gắn với clip.
- **Khi người dùng phải xác nhận**: nhiều ứng viên cùng chữ ký; clip có nhãn `shot_id` nhưng nguồn/In/Out khác hẳn; clip trong plan mà không tìm thấy; clip lạ do người dùng thêm (loại "user", chỉ cần ghi nhận, không cần xác nhận trừ khi chồng lên cue SFX).

---

## 2. Đọc lại Timeline (readback)

### 2.1 Đã có [V]
`getSequenceInfo` ([premiere.jsx](anm-premiere-panel/jsx/premiere.jsx)) trả về: name, `sequenceID`, fps, width/height, duration, playhead, in/out, số marker, và với mọi clip của mọi track video/audio: `name, start, end, inPoint, outPoint, media` (đường dẫn), cùng `muted` của track. Tất cả là **giây dạng số thực**, không phải ticks.

### 2.2 Thiếu so với yêu cầu
| Cần | Hiện có? | Cách có |
|---|---|---|
| Clip instance ID | Không | `nodeId` [D/T] + chữ ký + nhãn tên |
| Source In/Out | Có (`inPoint/outPoint`, giây) | Chuyển sang ticks (`.ticks`) để tránh sai số float [D] |
| Timeline start/end | Có (giây) | tương tự, dùng ticks |
| Track index | Có ngầm (thứ tự mảng) | Ghi tường minh |
| Enabled/disabled | Không | `TrackItem.disabled` [D] |
| Speed / time remap | Không | `getSpeed()`, `isSpeedReversed()` [D/T]. **Keyframe time remapping thì không đọc được** qua API này [T], phải coi là giới hạn |
| MasterClip ID | Không (chỉ đường dẫn) | `projectItem.nodeId` [V cho project item] |
| Voice/audio hiện có | Có, tất cả clip audio | cần phân loại clip "voice của App" so với còn lại |
| Phát hiện thay đổi | Không có cơ chế | Mục 3 |
| Đọc có đầy đủ không | Không (lỗi trong vòng lặp có thể bị nuốt, và `getSequenceInfo` không có cờ `complete`) | Thêm số đếm/đủ-thiếu (mục 3) |
| Kích thước phản hồi | chưa đo | `bridge.request` mặc định timeout 15 s ([bridge.py](backend/app/premiere/bridge.py)); sequence 300+ clip phải thử [T] |

### 2.3 Giới hạn của kênh hiện tại
- ExtendScript chạy đồng bộ trong Premiere: đọc timeline lớn có thể treo UI trong lúc đọc [T].
- Chỉ đọc được sequence **đang mở** (`activeSequence`). Nếu người dùng đổi sequence giữa chừng, readback trả sequence khác: phải đối chiếu `sequenceID`.
- Đọc live phản ánh trạng thái **chưa lưu**; đọc từ `.prproj` phản ánh lần lưu cuối. Có thể dùng `.prproj` làm kênh kiểm chứng thứ hai (đọc được GUID của MasterClip/Sequence/Track mà API có thể không trả, mục 1.2) nhưng bị trễ so với live và Premiere phải đã lưu. Cân nhắc, không bắt buộc.

---

## 3. Picture Lock Snapshot và Fingerprint (thiết kế tối thiểu)

### 3.1 Snapshot (JSON, một file mỗi dự án, ví dụ `plans/picture_lock.json`)
```json
{
  "schema_version": 1, "project_id": "...", "locked_at": "...", "locked_by": "user",
  "premiere": {"project_path": "...", "sequence_id": "<sequenceID>", "sequence_name": "...",
               "fps_ticks": 8475667200, "width": 2560, "height": 1440, "duration_ticks": 0},
  "plan_ref": {"visual_plan_fp": "...", "voice_timeline_fp": "..."},
  "clips": [{
    "lock_clip_id": "lc_0001", "shot_id": "p1_sh003 | null",
    "origin": "app | user",
    "kind": "video | audio", "track_index": 0,
    "node_id": "<TrackItem.nodeId|null>", "media_ref": "<masterclip nodeId|null>", "media_path": "normalised",
    "source_in_ticks": 0, "source_out_ticks": 0, "start_ticks": 0, "end_ticks": 0,
    "enabled": true, "speed": 1.0, "reversed": false, "voice_part_id": "null | p1"
  }],
  "readback": {"complete": true, "tracks_read": {"video": 3, "audio": 3}, "clips_read": 0, "clips_expected": 0, "unreadable": []},
  "fingerprint": {"picture": "sha256", "voice": "sha256", "all": "sha256"}
}
```
Dùng **ticks nguyên** (254.016.000.000/giây) thay vì giây thực, để so sánh chính xác.

### 3.2 Cái gì vào fingerprint, cái gì không
- **Vào** (ảnh hưởng thiết kế âm thanh): sequence_id, fps, kích thước (ảnh hưởng frame snap), duration; với mỗi clip video/audio theo thứ tự (track, start): media_ref/path chuẩn hóa, source In/Out, start/end, enabled, speed/reversed, kind; track nào bị mute/khóa; clip voice (vị trí và nguồn).
- **Ra**: playhead, in/out sequence, zoom, vị trí panel, selection, marker và màu nhãn, hiệu ứng hình (Scale/Position), **các clip trên track SFX của App** (nếu không thì ghi SFX làm đổi fingerprint của chính nó).
- Chia hai tầng: `picture` (video), `voice` (audio của voice) và `all`. Khi lệch, phân loại để dễ báo: *voice đổi* (mọi SFX cần kiểm lại), *shot di chuyển/trim* (chỉ cue gắn với shot đó), *shot xóa/thêm*.

### 3.3 Cổng chặn ghi SFX (fail-closed)
Trước mọi lần ghi cue vào Premiere:
1. Bridge phải kết nối và trả lời trong hạn; **timeout hoặc `premiere_not_connected` = chặn**, không giả định khớp.
2. `readback.complete` phải đúng: số clip đọc = số clip mà `numItems` báo, không clip nào đọc lỗi. Dữ liệu thiếu = chặn.
3. `sequence_id` hiện tại phải đúng với snapshot, project path đúng.
4. Tính lại fingerprint trên cùng quy tắc; khác = chặn và hiển thị diff (mục 3.4).
5. **Đọc lại một lần nữa ngay sau khi ghi** và so với "kỳ vọng sau ghi" (fingerprint ngoài track SFX không đổi), vì người dùng có thể đang sửa lúc ghi.

### 3.4 Diff khi lệch
Khớp clip hiện tại với snapshot theo bậc ở mục 1.5, rồi phân loại: không đổi / đã di chuyển / đã trim / đã xóa / mới thêm / mơ hồ. Cue SFX gắn với clip *không đổi* giữ nguyên; *di chuyển/trim* thì tính lại (mục 4); *xóa/mơ hồ* thì dừng chờ người dùng.

---

## 4. Gắn SFX vào clip và offset

Ba loại thời gian cần tách:
- **Source timestamp**: giây trong file nguồn (ví dụ vuốt vồ ở 12,40 s của file).
- **Clip offset**: khoảng cách từ đầu *clip đang hiện trên timeline* tới cue = `(source_t − source_in) / speed`.
- **Global timeline timestamp**: `clip.start + clip_offset`. **Chỉ là giá trị suy ra** và là bộ nhớ đệm, luôn tính lại từ clip, và là thứ ghi vào Premiere.

Lưu cue:
```json
{"cue_id": "sfx_0007", "sfx_file": "...", "duration_ticks": 0, "gain_db": 0, "state": "draft|approved|cancelled",
 "anchor": {"lock_clip_id": "lc_0007", "mode": "source|offset",
            "source_ticks": 0, "offset_ticks": 0, "snapshot_node_id": "...", "snapshot_signature": "(media,in,out)"},
 "derived": {"timeline_start_ticks": 0, "fingerprint": "..."}}
```
- `mode: source` (sự kiện trong hình, ví dụ cú vồ): sống sót qua đổi In/Out miễn là `source_ticks` còn trong `[in, out]`; nếu không thì cue mồ côi, cần xác nhận. Khi clip di chuyển hoặc trim đầu, offset tự co giãn theo công thức.
- `mode: offset` (nền, chuyển cảnh gắn với nhịp của shot): sống sót qua di chuyển, nhưng không theo source nếu trim đầu.
- Mặc định đề xuất: sự kiện âm thanh chính = `source`, ambience = `offset`. Event-Anchored chi tiết để sau.
- Speed ≠ 1: công thức chia speed; speed có keyframe thì **không tính được**, chặn (mục 7).
- Clip bị split: cue vẫn thuộc clip nào chứa `source_ticks`; không chứa clip nào thì mồ côi.

---

## 5. SFX Preview trong Premiere

Kênh hiện có đủ để làm, không cần engine riêng: nhập file SFX vào bin riêng, `overwriteClip` lên track audio, gắn/tắt bằng track mute hoặc clip disabled.

| Yêu cầu | Phương án | Mức |
|---|---|---|
| Track riêng cho SFX | Sequence do `createNewSequenceFromClips` mặc định có 3 track video và 3 track audio (30/10 trong `.prproj`) [V], App hiện chỉ dùng A1 cho voice. **A2/A3 trống có sẵn** nhưng người dùng có thể đang dùng cho nhạc. Tạo track mới bằng ExtendScript: không có API trực tiếp theo hiểu biết của tôi; thử `overwriteClip` với `audTrackOffset` vượt số track [T] | [V] / [T] |
| Cue ở trạng thái draft | Clip SFX đặt trên track riêng, tên `ANM_SFX\|<cue_id>`; trạng thái lưu ở JSON của App (Premiere không có khái niệm draft) | [T] |
| Bật/tắt để so sánh | `Track.setMute(1/0)` hoặc `TrackItem.disabled` [D]. Mute cả track là rẻ nhất | [D] |
| Duyệt | Giữ clip, bỏ mute, đổi `state=approved`; không cần ghi gì thêm vào Premiere | |
| Hủy | Chỉ xóa clip mà App có ghi (khớp `cue_id` trong tên **và** `media_path` là file SFX do App nhập **và** vị trí khớp bản ghi). Không xóa clip nào khác trên track | [T] |
| Không đụng footage/voice/âm thanh người dùng | Chỉ ghi vào track SFX đã chọn; trước khi ghi kiểm tra vùng đích trống. **`overwriteClip` sẽ đè clip nằm dưới**, nên bắt buộc kiểm trước, và nếu track có clip lạ thì chọn track khác hoặc dừng hỏi | [D] |
| Chạy lại không trùng | Trước khi ghi: quét track SFX, lấy các clip có tiền tố `ANM_SFX\|` rồi **đối soát theo cue_id** và thay (xóa bản cũ của chính cue đó rồi ghi), không cộng thêm | [T] |
| Hoàn tác (Ctrl+Z) của người dùng | Không điều khiển được; sau đó App chỉ đọc lại để biết | giới hạn |

Lưu ý: `buildSequence` gọi `clearTracks` (xóa mọi clip mọi track) nhưng chỉ trên sequence **vừa tạo** ([premiere.jsx](anm-premiere-panel/jsx/premiere.jsx)). Tuyệt đối không dùng lại hàm này cho sequence đã khóa.

---

## 6. Rủi ro chưa giải được chỉ bằng API hiện tại
1. **Không có ID clip instance chắc chắn** (file không có GUID cho track item; `nodeId` chưa chứng minh bền): chỉ giảm bớt bằng chữ ký + nhãn tên + xác nhận người dùng. Copy/paste tạo bản y hệt là không phân biệt được tuyệt đối.
2. **Keyframe time remapping, speed ramp** không đọc được: cue gắn source time sau clip đó có thể lệch mà không phát hiện được. Fingerprint chỉ biết "có speed ≠ 1" nếu `getSpeed` trả đúng.
3. **Clip lồng nhau, multicam, adjustment layer, linked A/V**: nguồn không phải file đơn; cần phát hiện và từ chối hoặc coi là "mờ".
4. **Người dùng sửa lúc App đang ghi**: ExtendScript không khóa timeline. Chỉ giảm được bằng đọc trước/sau.
5. **Live và đã lưu khác nhau**: ghi SFX làm project dirty; việc lưu không nằm dưới quyền App.
6. **Hiệu năng/timeout** khi đọc sequence lớn qua panel.
7. **Phụ thuộc ExtendScript/CEP**: Adobe đang chuyển hướng sang UXP; chưa kiểm tra lộ trình hỗ trợ [chưa xác minh]. Đây là quyết định kiến trúc ngoài phạm vi.
8. **Tên sequence trùng** trong cùng phút ([execute.py:117](backend/app/build/stages/execute.py#L117)): `buildSequence` trả `seq.name`, không trả `sequenceID`; cần sửa trước khi Picture Lock dựa vào nó.

---

## 7. Kế hoạch MVP (chỉ sau khi Phase 0 xác nhận)

**Phase 0 (khảo sát thực, không sửa repo, ~1 giờ):** chạy probe trong Premiere với project thử, ghi kết quả vào bảng 1.4:
- P1: `nodeId` của track item có tồn tại, có khác nhau cho từng clip?
- P2 đến P6: sau di chuyển, đổi In/Out, đổi track, copy/paste, split: `nodeId` giữ hay đổi, `name` có giữ?
- P7: lưu, đóng, mở lại: `nodeId` có đổi; `name` ghi bằng script có sống sót?
- P8: `disabled`, `getSpeed`, `isSpeedReversed`, `Track.setMute` có chạy; time remapping keyframe thì trả gì?
- P9: tạo track audio mới bằng `overwriteClip` với `audTrackOffset` quá số track?
- P10: đo thời gian đọc cả sequence 300 clip qua bridge.
Mỗi kết quả đổi nhãn [T] thành [V] hoặc loại bỏ phương án.

**Phase 1 (read-only, bắt buộc trước hết):** mở rộng readback (ticks, track index, enabled, speed, nodeId, cờ `complete`, `sequenceID` được `buildSequence` trả về); backend lưu `picture_lock.json` + fingerprint; lệnh "Lock Picture" sau Human Review; hiển thị diff khi lệch. Chưa ghi gì vào Premiere.

**Phase 2:** nếu P1 đến P7 cho thấy nodeId không bền: gắn nhãn `shot_id` vào tên clip lúc `buildSequence`; thêm bậc đối chiếu và hộp thoại xác nhận mơ hồ.

**Phase 3:** mô hình dữ liệu cue SFX (mục 4) và cổng chặn ghi (mục 3.3). Chưa cần Event-Anchored.

**Phase 4:** ghi cue draft vào track SFX, mute/bật, duyệt, hủy, chạy lại idempotent (mục 5).

**Không làm trong MVP:** engine nghe thử riêng, tự động chọn SFX hàng loạt, cue gắn theo sự kiện chi tiết, sửa keyframe âm thanh.

## Phụ lục: tóm tắt trạng thái bằng chứng
- **[V] Đã xác minh:** backend chưa dùng readback; `buildSequence` không trả ID clip/sequence; sequence tên theo phút; mỗi lần execute tạo sequence mới; `.prproj`: MasterClip, Sequence, Track có GUID bền, track item chỉ có ObjectID đánh lại mỗi lần lưu; sequence mặc định có 3 track video/3 track audio; plan thật dùng cùng file Stock nhiều lần.
- **[D] Có theo tài liệu, chưa thử:** `TrackItem.nodeId/name/disabled/getSpeed`, `Track.setMute`, `Sequence.sequenceID`, ticks.
- **[T] Phải thử thật:** độ bền của `nodeId` qua mọi thao tác; ghi `name` và sống qua lưu/mở; tạo track audio mới; hiệu năng đọc; thao tác copy/paste và split.

---

## Cập nhật Phase 0 (2026-11-18): kết quả đo trên Premiere thật

Nguồn: `tools/premiere_probe/probe_out/20261118-104007/` (đọc sequence `ANM-29-k1-test2 - 20261118-1021`, 55 clip) và lệnh `readLive` mới, chạy trên bản sao `ANM-29-k1-probe-test.prproj`. Tất cả chỉ đọc. Không kết quả nào ở đây đến từ Premiere giả.

**Đã đo (nhãn [V] trên Premiere thật, Premiere Pro 25.1.0):**
- Đọc đủ 55/55 clip (54 trên V1, 1 voice trên A1), không trường nào lỗi, 60-76 ms cho cả sequence. `TrackItem.nodeId` có mặt trên cả 55 clip, **duy nhất**, và hai lần đọc liên tiếp cho cùng id.
- Đọc được: `nodeId`, `name`, `type`, `mediaType`, start/end/inPoint/outPoint/duration dạng **ticks nguyên**, `disabled`, `getSpeed()` (=1 trên mọi clip), `isSpeedReversed()` (=false), `getLinkedItems()`, `projectItem.nodeId`, đường dẫn media, `isMuted()/isLocked()` của track.
- Có trong API: `TrackItem.move`, `Track.setMute`, `Sequence.setPlayerPosition`, `qe.getVideoTrackAt`, `qe.addTracks`. **Không có**: `Sequence.addTracks`, `TrackItem.setOverrideColorSpace`.
- Dạng của nodeId: số hex tăng dần (`000f4241`, `000f4243`, ...), `projectItem.nodeId` của clip luôn ngay sau (`000f4242`). Trông như bộ đếm cấp phát lúc chạy chứ không phải GUID lưu trong file; **đây mới là quan sát, chưa là bằng chứng** về việc nó có bền qua lưu/mở lại hay không.
- Bản sao tạo bằng Save As giữ **cùng `sequenceID`** (`64a7b2a4-5361-445c-96ba-f08ecc7f9ee4`) với sequence gốc.
- Sequence thật có một file được dùng 3 lần, nhưng với In/Out khác nhau: chưa có cặp nào cùng file và cùng In/Out.
- `readLive` từ chối đúng trên Premiere thật: sai project (`WRONG_PROJECT`), sai sequenceID (`WRONG_SEQUENCE`), thiếu `allow_project` (`READONLY`), và lệnh ghi bị chặn ở phía Python. Phiên chạy thử `start` + `begin T01` + `done T01` (không chỉnh sửa) cho `NOT_TESTED`, không phải PASS.

**Chưa kiểm thử (vẫn là giả định, `NOT_TESTED`):** nodeId qua Move, Trim, Change Track, Alt-drag, Copy/Paste, Split, Undo, Save/Reopen và Restart (T01-T14); hai clip cùng file cùng In/Out; speed 50% và reverse sau khi đổi; ghi và độ bền của `TrackItem.name` (chỉ chứng minh được bằng chế độ scratch có ghi); tạo audio track, cue SFX, mute, xóa đúng cue (S10-S29, SFX Preview). **Không suy ra từ Premiere giả.**

**Kết luận hiện tại về định danh clip:** chưa quyết định. Dùng chữ ký (file + In/Out + vị trí + thứ tự) cộng xác nhận người dùng; coi nodeId chỉ là gợi ý cho tới khi T01-T14 có kết quả. Cách chạy: `tools/premiere_probe/README.md`, mục "Chế độ phiên chỉ-đọc".
