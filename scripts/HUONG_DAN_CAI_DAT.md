# Cài Wildlife AI Editor trên máy mới (Windows)

Gói này là bản **portable**: mã nguồn app, panel Premiere và script cài. Không có file cài `.exe`. Cài một lần, mất khoảng 10 đến 20 phút (cần Internet).

## Máy cần có trước
| Thứ cần | Cài bằng | Ghi chú |
|---|---|---|
| Python 3.11 trở lên | `winget install Python.Python.3.11` | Nhớ tick "Add python.exe to PATH" |
| Node.js LTS (có npm) | `winget install OpenJS.NodeJS.LTS` | |
| FFmpeg (ffmpeg và ffprobe) | `winget install Gyan.FFmpeg` | Phải nằm trong PATH |
| Adobe Premiere Pro 2025 | (đã có bản quyền) | Panel được cài vào đúng tài khoản Windows này |
| Claude Code đã đăng nhập, hoặc khóa API Anthropic | | Cần cho các bước dùng Claude (kế hoạch dựng) |

Sau khi cài xong các thứ trên, mở một cửa sổ terminal **mới** (để PATH có hiệu lực).

## Cài
1. Giải nén zip vào một thư mục có đường dẫn ngắn, không dấu, ví dụ `D:\WildlifeAIEditor`. Không để trong thư mục đang đồng bộ OneDrive nếu có thể.
2. Bấm đúp **`Setup.bat`** (hoặc chạy `powershell -ExecutionPolicy Bypass -File Setup.ps1`). Script sẽ:
   - kiểm tra Python, Node.js, FFmpeg và báo thiếu gì;
   - tạo môi trường Python cho backend và cài các gói đã khóa phiên bản (`backend\requirements.txt`);
   - cài giao diện (`npm ci`, `npm run build:web`);
   - cài panel **ANM Video Assistant** vào Premiere (bật chế độ cho phép panel chưa ký, chỉ cho tài khoản này);
   - tạo biểu tượng **Wildlife AI Editor** trên màn hình nền.
3. Nếu dùng **Auto SFX** (phân tích footage để đặt tiếng thú, ambience, bước chân), chạy thêm `Setup.bat -WithSfxEnv`. Bước này tải khoảng 6 GB, cần card NVIDIA để chạy nhanh (khoảng 4 giây xử lý cho mỗi giây footage). Không có GPU vẫn chạy nhưng rất chậm. Lần phân tích đầu tiên còn tải mô hình SigLIP từ Hugging Face.
4. Khởi động lại Premiere Pro, mở **Window > Extensions > ANM Video Assistant**.

## Lần chạy đầu
- Mở app bằng biểu tượng trên màn hình nền, chọn **thư mục workspace** (nơi lưu dự án, do bạn chọn).
- Trong Cài đặt: đăng nhập Claude hoặc nhập khóa API, chọn **thư mục kho SFX** của máy này.
- Bước phiên âm lần đầu tự tải mô hình faster-whisper `medium.en` khoảng 1,5 GB.

## Cái gì KHÔNG đi theo gói (phải làm lại trên máy mới)
- Dự án, workspace, footage, voice, nhạc: là dữ liệu của bạn, copy riêng nếu cần.
- Kho SFX (thư mục `Kho sound`) và các tùy chỉnh cá nhân: copy riêng; chọn lại đường dẫn trong Cài đặt.
- Đăng nhập Claude, khóa API (lưu trong Windows Credential Manager của từng máy).
- Tùy chỉnh cá nhân của Auto SFX nằm ở `%APPDATA%\WildlifeAIEditor\sfx\` trên máy cũ. Máy mới **vẫn dùng đầy đủ Auto SFX với quy tắc và mức âm lượng đã chốt** (chúng nằm trong gói). Phân loại ambience đã chốt (`ambience_overrides.json`) **đi kèm trong gói** và được dùng tự động; không có phân loại này thì app không đặt được ambience. Nó trỏ tới file theo tên thư mục và tên file (ví dụ `Ambient/wind grass.mp3`), nên kho SFX trên máy mới phải giữ cùng cấu trúc. Máy nào có file riêng trong thư mục trên thì file riêng được ưu tiên. Nếu từng tạo `animal_rules.json` hoặc `sfx_overrides.json` ở đó thì copy luôn. **Đừng copy** `library_index.json` và `bed_stats_cache.json` (bộ nhớ đệm, ghi đường dẫn của máy cũ; máy mới tự quét lại kho), `yolov8s.pt` và `env` (do bước `-WithSfxEnv` tạo).

## Nếu có lỗi
- "Missing ..." khi chạy Setup: cài thứ còn thiếu, mở terminal mới, chạy lại. Setup chạy lại được nhiều lần.
- Panel Premiere báo chưa kết nối: khởi động lại Premiere, mở panel từ Window > Extensions.
- App không lên: xem file `wildlife-ai-editor\start.log` (tạo khi mở bằng `Start.vbs`).
- Đừng mở bản sao project để chạy "Ghép vào Premiere" khi Picture Lock gắn với project khác: app sẽ báo WRONG_PROJECT.

## Gỡ
Xóa thư mục gói và biểu tượng, xóa `%APPDATA%\Adobe\CEP\extensions\com.anm.premierepanel`. Dữ liệu workspace do bạn tự giữ hoặc xóa.
