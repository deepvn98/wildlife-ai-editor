# Premiere probe (Phase 0: Picture Lock & SFX)

Bộ thử nghiệm độc lập để kiểm chứng trên Premiere thật các giả định trong `PICTURE_LOCK_SFX_FEASIBILITY.md`. Không dùng Bridge của app, không sửa
pipeline, skill hay scheduler. Chưa phải Picture Lock hay SFX Planner.

## Chế độ phiên chỉ-đọc trên bản sao project (T01-T14): dùng chế độ này để kiểm tra nodeId

Bạn tự chỉnh footage trên **bản sao** (File → Save As); probe chỉ **đọc** Timeline trực tiếp từ Premiere trước và sau mỗi thao tác rồi so sánh. Không Save, không chuyển
project/sequence, không gọi lệnh ghi. Phiên nằm trên đĩa (`probe_out\session-<giờ>\`), sống qua việc đóng Premiere và Python. Chế độ scratch bên dưới giữ nguyên.

Bắt buộc có `--allow-project <đường dẫn tuyệt đối của bản sao>`; thiếu thì từ chối. Sai project hoặc sai sequence (so cả đường dẫn và `sequenceID`) thì từ chối và báo rõ.

```
$py = "backend\.venv\Scripts\python.exe"; $p = "tools\premiere_probe\session_probe.py"
& $py $p start --allow-project "<bản sao>.prproj"   # khóa project + sequenceID, chụp baseline
& $py $p status                                      # trạng thái các phép thử và bước tiếp theo
& $py $p begin T01                                   # chụp TRƯỚC + hướng dẫn thao tác trong Premiere
#   ... bạn làm thao tác trong Premiere ...
& $py $p done T01                                    # chụp SAU, so sánh, lưu kết quả
& $py $p begin T01 --redo                            # làm lại một phép thử (snapshot cũ được giữ)
& $py $p wait                                        # chờ Premiere + panel quay lại (sau khi khởi động lại)
& $py $p report                                      # REPORT.md + results.json
```

`done` không có thay đổi nào → `NOT_TESTED` (không bao giờ là PASS). Đọc thiếu clip, mất kết nối, sai sequence → `READBACK_ERROR`, giữ nguyên snapshot "trước", chạy lại đúng `done`.
T11 và T12 gọi `done` **hai lần** (sau thao tác, rồi sau Ctrl+Z). T13/T14: `begin` → lưu, đóng/mở lại (hoặc thoát Premiere) → `done` (tự chờ tới 3/7 phút).
Trạng thái: PASS, FAIL, AMBIGUOUS, UNSUPPORTED, NOT_TESTED, MANUAL_REQUIRED, READBACK_ERROR. Mỗi snapshot là một file riêng `snapshots\<giờ>_<test>_<pha>.json`, không bao giờ ghi đè.

### T15-T18: chỉnh sửa footage tự do

Dùng cùng lệnh `begin` / `done` / `--redo` / `report` / `reeval`. Mỗi `done` đối chiếu hai snapshot và **tính toán đủ mọi clip của cả hai bên** (mỗi clip đúng một loại: không đổi, thay đổi,
thêm, xóa, thay thế, split, ripple, hệ quả ghi đè, hoặc mơ hồ). Nhiều thay đổi hợp lệ cùng lúc không bị coi là lỗi. Trường hợp không đối chiếu chắc chắn → `AMBIGUOUS` kèm danh sách ứng viên, không đoán.

| Test | Thao tác trong Premiere | Probe báo |
|---|---|---|
| **T15** Thêm | Kéo 1 hoặc nhiều clip từ **Project panel** vào chỗ **trống** (V2/V3 hoặc sau clip cuối V1) | Từng clip mới: nodeId, track, file, source In/Out, vị trí; id có mới và khác nhau không. Thả đè lên clip khác chỉ được giải thích khi phần bị đè nằm trọn trong clip mới |
| **T16** Xóa | Chọn clip, **Delete** (để lại khoảng trống) hoặc **Shift+Delete** (ripple). Chỉ dùng một kiểu | Clip nào biến mất, id đã vắng ở snapshot sau; ripple được nhận ra, không đếm thành nhiều lần Move. Clip chỉ đổi id mà có clip y hệt → `AMBIGUOUS` (không coi là xóa) |
| **T17** Thay | **Alt+kéo** clip khác từ Project panel đè lên clip mục tiêu (Replace), hoặc kéo footage khác phủ lên nó | Clip cũ và clip mới. Nếu Premiere **giữ nguyên nodeId** nhưng đổi file → báo `node_id_reused` và `identity_key_must_include_media`. Nhiều ứng viên hoặc cùng file → `AMBIGUOUS` |
| **T18** Nhiều thay đổi | Làm hết trước `done`, mỗi thao tác trên clip khác nhau: thêm 2, xóa 1, thay 1, trim 1, move 1, split 1, đổi track 1 | Báo cáo đầy đủ từng loại. `--expect` (tùy chọn) so đếm: `done T18 --expect "added=2,deleted=1,replaced=1,trimmed=1,moved=2,split=1,track_changed=1"` (trim từ mép trái cũng tính là moved) |

```
& $py $p begin T15       # ... thao tác ...      & $py $p done T15
& $py $p begin T16       # ... thao tác ...      & $py $p done T16
& $py $p begin T17       # ... thao tác ...      & $py $p done T17
& $py $p begin T18       # ... thao tác ...      & $py $p done T18 --expect "added=2,deleted=1,replaced=1,trimmed=1,moved=2,split=1,track_changed=1"
& $py $p report
```
`reeval T15` đến `T18` đánh giá lại từ snapshot đã lưu. `begin Txx --redo` làm lại (snapshot cũ được giữ).

## Chạy

Premiere đang mở và đã cài panel ANM (`anm-premiere-panel\install.ps1`, đã khởi động lại Premiere). Chỉ cần **một** trang CEP của ANM đang chạy
(helper `loader` ẩn là đủ; không cần mở panel). Từ thư mục dự án:

```
backend\.venv\Scripts\python.exe tools\premiere_probe\run_probe.py
```

Probe nối vào Premiere qua cổng debug của trang CEP (8088-8099) và chạy `probe.jsx` bằng `$.evalFile`. Bạn không phải dán code vào Console.
Kết quả nằm ở `tools\premiere_probe\probe_out\<thời gian>\`: `REPORT.md` (đọc), `results.json` (dữ liệu thô + kết luận), `raw\` (từng ảnh chụp Timeline trước/sau mỗi thao tác).

| Lệnh | Việc |
|---|---|
| (không tham số) | Phần chỉ-đọc luôn chạy. Phần ghi chỉ chạy nếu Premiere **chưa mở project nào** hoặc đang ở project scratch. Nếu đang mở project khác, các phép thử ghi được đánh `NOT_TESTED` kèm lý do |
| `--readonly` | Chỉ đọc sequence đang mở (R01-R03). Không tạo, không ghi gì. An toàn với project thật |
| `--switch-project` | Cho phép **lưu** project đang mở (không bỏ thay đổi), chuyển sang project scratch để chạy phép thử ghi, rồi mở lại project cũ ở cuối |
| `--resume <thư mục>` | Làm tiếp một lần chạy: hoàn tất các bước thủ công, bỏ qua phép thử đã xong |
| `--only R01,S13` | Chỉ chạy các phép thử nêu tên |
| `--non-interactive` | Không chờ Enter. Bước thủ công thành `MANUAL_REQUIRED` và hoàn tất bằng `--resume` |
| `--perf-max 100` | Dừng bậc thang hiệu năng sớm (50/100/200/300) |
| `--timeout 120` | Giây cho MỖI lời gọi vào Premiere. Không bao giờ tự tăng |

## Quy trình đầy đủ (S10-S29), chạy từ thư mục dự án

Thư mục dự án: `c:\Users\Admin\OneDrive\Desktop\Claude-ANM\wildlife-ai-editor`. Dùng lại lần chạy chỉ-đọc `probe_out\20261118-104007` (R01-R03 đã PASS, được giữ nguyên).

0. Trong Premiere: **Ctrl+S** project đang mở (tiêu đề cửa sổ không còn dấu `*`). Panel ANM/loader phải đang chạy (probe nối được vào Premiere).
1. Kiểm tra bảo vệ, chỉ đọc: `backend\.venv\Scripts\python.exe tools\premiere_probe\run_probe.py --check-switch` → phải in `YES`.
2. Chạy trên scratch: `backend\.venv\Scripts\python.exe tools\premiere_probe\run_probe.py --resume tools\premiere_probe\probe_out\20261118-104007 --switch-project --non-interactive`
   Chạy S10-S14, S17, S18, S20-S27, S29. Có thể mất vài phút (S29 dựng 300 clip). Cuối lần chạy, project **scratch vẫn mở** cho bước thủ công; project của bạn chưa được mở lại.
3. Làm thủ công trong Premiere, sequence `ANMPROBE_main` (hướng dẫn nằm trong `REPORT.md` và in ra màn hình): **S15** kéo clip Mandelbrot lên V3; **S16** Alt+kéo clip GRADIENT ra vùng trống sau 44 s; **S28** speed 50% cho clip SMPTE ~15 s và Reverse cho clip SMPTE ~21 s; **S17** chỉ nếu probe báo QE razor không có (Ctrl+K giữa clip PATTERN).
4. Đánh giá các bước thủ công: chạy lại đúng lệnh ở bước 2. Giờ S19 ghi lại timeline (đã gồm các chỉnh sửa tay) và in các bước khởi động lại.
5. S19: trong Premiere **Ctrl+S**, thoát hẳn Premiere, mở lại, mở `tools\premiere_probe\probe_out\_scratch\ANMPROBE.prproj` và sequence `ANMPROBE_main`.
6. Hoàn tất: lại lệnh ở bước 2. S19 được đánh giá, S99 so sánh hash project sản xuất, và project của bạn được mở lại. Muốn bỏ S19: thêm `--restore-now` vào lệnh ở bước 4 (project của bạn được mở lại ngay).

Báo cáo: `tools\premiere_probe\probe_out\20261118-104007\REPORT.md` và `results.json`. Nếu một bước lỗi giữa chừng, tiến độ đã lưu: chạy lại đúng lệnh đó.

## Bảo vệ project đang mở (`--switch-project`)

- Probe **không bao giờ lưu, đóng hay sửa** project đang mở. Nó chỉ rời khỏi project đó sang scratch và mở lại ở cuối.
- Trước khi chuyển, probe đọc tiêu đề cửa sổ Premiere bằng UI Automation. Premiere thêm dấu `*` khi project có thay đổi chưa lưu: có `*` thì **từ chối**, đọc không được tiêu đề thì **từ chối** (trừ khi bạn thêm `--confirm-original-saved`). Dấu `*` là quy ước của Premiere, chưa được kiểm chứng ở đây vì việc đó cần sửa một project thật; nếu quy ước sai, Premiere sẽ tự hiện hộp thoại "Save changes?" và bạn là người quyết định.
- Probe chụp một bản sao `.prproj` (`probe_out\...\backup\`) và sha256 trước khi chuyển, rồi so sánh sau cùng (S99). Khác nhau là FAIL kèm hướng dẫn khôi phục.
- `ANM-29-k1-test2` không bị ghi: mọi lệnh ghi trong `probe.jsx` chỉ chạy khi project đang mở nằm trong `_scratch` và sequence tên `ANMPROBE_*`.
- Không chuyển được an toàn (project chưa lưu, project "Untitled", không đọc được trạng thái) thì dừng và nói rõ lý do trong `REPORT.md`, không chạy phép thử ghi.

## An toàn

- `probe.jsx` từ chối mọi lệnh ghi trừ khi project đang mở nằm trong thư mục scratch **và** sequence đang mở tên `ANMPROBE_*`. Có test chứng minh việc này.
- Phép thử ghi dùng project `probe_out\_scratch\ANMPROBE.prproj` với media tổng hợp do ffmpeg tạo ra (không dùng footage của bạn).
- Cue SFX chỉ được ghi vào vùng đích đã kiểm là trống, và chỉ xóa clip có đúng nhãn `ANMPROBE_CUE|<id>` **và** đúng file SFX.
- Trường đọc không được báo `{"_err": ...}` và đếm lại, không thay bằng giá trị mặc định.
- Không sửa `anm-premiere-panel`, không sửa project `.prproj` của dự án (đọc `.prproj` chỉ dùng làm tham khảo trong báo cáo khảo sát, không thay thế kiểm chứng live).

## Danh sách phép thử

Tự động (A) và thủ công (M). Với S13-S19, `PASS` nghĩa là **nodeId được giữ nguyên**, `FAIL` nghĩa là **nodeId đã đổi**: cả hai đều là kết quả đo.

| id | Phép thử | Loại |
|---|---|---|
| P00 | Kết nối, nạp probe.jsx | A |
| R01 | Đọc sequence đang mở: số clip đọc = số clip Premiere báo, nodeId duy nhất, hai lần đọc giống nhau, ticks nguyên | A, chỉ-đọc |
| R02 | Những thành viên API nào tồn tại (chỉ `typeof`) | A, chỉ-đọc |
| R03 | Từng trường (nodeId, name, In/Out, enabled, speed, reverse, ...) đọc được trên mọi clip hay không | A, chỉ-đọc |
| S10 | Tạo project + sequence scratch (media tổng hợp) | A |
| S11 | Mỗi clip có nodeId riêng, kể cả hai clip **cùng file cùng In/Out** (twins) | A |
| S12 | Ghi nhãn vào `TrackItem.name`, đọc lại | A |
| S13 | Di chuyển clip bằng API | A |
| S14 | Đổi source In/Out bằng API | A |
| S15 | Chuyển clip sang track khác | **M** |
| S16 | Duplicate / copy-paste (bản sao có nodeId mới không, có mang nguyên nhãn không) | **M** |
| S17 | Razor/split: thử API QE trước, không được thì thủ công | A, hoặc **M** |
| S18 | Lưu, đóng, mở lại project | A |
| S19 | Đóng hẳn và mở lại Premiere | **M** |
| S20 | Tạo thêm audio track từ script (QE `addTracks`) | A |
| S21-S26 | Cue SFX: ghi lên track trống; không đụng V1/Voice/audio người dùng; ghi lại cùng cue không trùng; từ chối track có audio người dùng; mute/unmute; chỉ xóa đúng cue của App | A |
| S27 | Disable/enable clip, đọc lại cờ `disabled` | A |
| S28 | Speed 50% và reverse có hiện trong readback không | **M** |
| S29 | Thời gian và dung lượng đọc ở 50/100/200/300 clip (dừng nếu một lần đọc quá 60 s) | A |

## Các bước thủ công

Probe in hướng dẫn ngay lúc cần (và ghi trong `REPORT.md`). Ba bước độc lập nhau (S15, S16, S28) dùng clip khác nhau nên làm cùng lúc được:
S15 kéo clip Mandelbrot lên V3; S16 Alt+kéo clip GRADIENT ra vùng trống sau 44 s; S28 đặt speed 50% cho clip SMPTE ở khoảng 15 s và Reverse cho clip SMPTE ở khoảng 21 s.
S19: Ctrl+S, thoát hẳn Premiere, mở lại, mở `ANMPROBE.prproj` và sequence `ANMPROBE_main`, rồi Enter (probe chờ tối đa 4 phút).

## Kiểm thử bộ probe

```
backend\.venv\Scripts\python.exe -m pytest tools\premiere_probe\tests -q
```

13 test chạy `probe.jsx` thật trong một Premiere **giả** (`tests\mock_premiere.js`, cần node). Chúng chứng minh logic, guard an toàn, xử lý trường thiếu
và phân loại kết quả. Chúng **không** nói gì về hành vi của Premiere thật.
