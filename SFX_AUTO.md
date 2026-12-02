# SFX & Ambience tự động (Bước 3)

AI phân tích Timeline Premiere đã khóa (Picture Lock), chọn và ghép SFX + Ambience hoàn toàn local. Bạn chỉ nghe lại thành phẩm và chỉnh nếu cần. Mục tiêu chất lượng 80–90 %, không chính xác tuyệt đối.
Không gọi AI trả phí nào lúc chạy; không gửi gì ra ngoài. Không đổi pipeline 13 bước, Picture Lock hay giao thức Bridge (chỉ thêm lệnh mới cho panel).

## Luồng
1. **Picture Lock** (đã có) → hình ảnh khóa.
2. **Phân tích & lập kế hoạch** (thẻ "SFX & Ambience tự động" ở trang Kế hoạch dựng):
   - xác minh Picture Lock = VALID (đọc Premiere mới); khác VALID thì dừng;
   - phân tích từng clip footage bằng worker local (YOLOv8s + optical flow + SigLIP), kết quả lưu cache theo file nguồn + khoảng In/Out + phiên bản phân tích (không phân tích lại nếu không đổi);
   - lập kế hoạch: nền gió, côn trùng, chim, nước; bước chân (liên tục ở cảnh lội nước, từng sự kiện ở nơi khác); tiếng động vật theo quy tắc chung (xem mục "Tiếng động vật theo dữ liệu").
3. **Ghép vào Premiere**: xác minh Picture Lock lần nữa → mỗi vai trò một track audio riêng → clip tên `ANM_SFX|<VAI TRÒ>|<cue>` → đọc lại → xác minh hình ảnh không đổi. Không lưu project (bạn bấm Ctrl+S).
4. **Gỡ SFX tự động**: chỉ gỡ clip có tên bắt đầu `ANM_SFX|`. Voice và clip của bạn không bị đụng tới. Các track trống còn lại (xóa tay nếu muốn).

## Quy tắc đã chốt (trong code)
- Mức âm cố định theo loại (`sfx/levels.py`): dế/ve/nước −20 dB, chim −15 dB, động vật và hành động −10…−15 dB, voice +10 dB (không do module này ghép).
- Chân đệm (sư tử, báo, linh cẩu) trên cỏ: chỉ dùng `Running/Animal run grass_1,2,3`, không bao giờ dùng file móng guốc.
- Lội nước/bùn: 7 file bước chân nước dùng chung cho thú có chân trong `WADING_SPECIES`; không dùng cho chim, cá, bò sát.
- Ambience: chỉ dùng file bạn đã duyệt trong `ambience_overrides.json` (duyệt theo tên, **không ghi nhận là đã nghe**). File chỉ dựa vào tên thì không tự chọn.
- Chỗ thư viện thiếu file thì ghi vào "gaps", không dùng file thay thế sai.

## Tiếng động vật theo dữ liệu (loài + sự kiện + ngữ cảnh → file)
- Không còn nhánh code riêng cho từng loài. Chỉ mục thư viện gán cho mỗi file: **loài** (từ tên thư mục) và **sự kiện** (từ tên file): VOCALIZATION (kêu), FEEDING (ăn), CONTACT (đánh nhau, cắn), OTHER (thở, khịt, uống, ambient: không bao giờ tự đặt), cùng FOOTSTEPS và AMBIENCE như trước.
- Quy tắc đặt nằm trong `backend/app/sfx/data/animal_rules.json`: bản đồ thư mục → loài, từ khóa sự kiện, bộ lọc file theo loài, và các quy tắc theo ngữ cảnh: PRESENCE (loài có mặt: một tiếng, cách nhau), HERD (từ 3 con: nhiều tiếng, mỗi tiếng một file), OPEN_MOUTH (há miệng gầm), YOUNG (con non).
- Muốn thêm loài hay quy tắc: tạo `%APPDATA%\WildlifeAIEditor\sfxnimal_rules.json` (cùng cấu trúc; mục cùng `id` thì thay thế, `id` mới thì thêm, `"disabled": true` thì bỏ). Không phải sửa Planner. Điều kiện: bộ phân tích nhận ra loài đó (danh sách trong `vision/defs.py`); thêm loài mới vào danh sách đó thì phải phân tích lại.
- Sai nhãn một file: ghi `"event": "OTHER"` (hoặc loại khác) cho file đó trong `sfx_overrides.json`.
- Chưa tự đặt: FEEDING và CONTACT, vì bộ phân tích chưa có bằng chứng "đang ăn" / "đánh nhau" (bước 2: cần phân tích lại).

## Ngữ cảnh lời dẫn (Auto SFX đọc cùng hình ảnh)
- **Nhãn lời dẫn** do Claude gán từ các nhịp của Bước 3 (loài, VOCALIZATION, FEEDING, CONTACT, HERD, YOUNG; khẳng định hoặc phủ định; độ chắc chắn; đoạn trích nguyên văn). Lưu ở `parts/<phần>/analysis/narrative_beats_sfx.json`, **file riêng**: `narrative_beats.json`, `PROMPT_VERSION`, `own_input` và vân tay của Bước 3 không đổi, nên Bước 4 đến 13 không bị lỗi thời.
- **Dự án mới:** Bước 3 gán nhãn ở cuối (mỗi phần một lời gọi; lỗi không làm hỏng Bước 3). **Dự án cũ:** bấm "Gán nhãn lời dẫn" trên thẻ Auto SFX (chỉ chạy hàm gán nhãn, không chạy lại Bước 3). Bấm "Phân tích & lập kế hoạch" **không gọi Claude**, chỉ đọc nhãn.
- **Ánh xạ với Voice thật:** mỗi nhịp được đặt lên timeline theo vị trí clip voice đọc lại **mới** từ Premiere (chỉ đọc). Voice không tìm thấy, bị tắt, đổi tốc độ, không phải bản voice của pipeline, hoặc nhãn lỗi thời: phần đó dùng hình ảnh thuần và kế hoạch ghi lý do.
- **Lời dẫn chỉ là ngữ cảnh, không phải sự thật:** AFFIRMED nới ngưỡng hình (loài phải có trong hình) và làm đàn dày hơn; NEGATED loại tiếng chỉ dựa trên sự hiện diện, nhưng không huỷ tiếng có bằng chứng hình rõ (há miệng gầm); ABSENT và UNKNOWN (không có lời dẫn đã xác minh) để hình quyết định.
- **Sư tử con (YOUNG):** chưa có bộ nhận diện con non đã kiểm chứng (từng thấy điểm 0,88 trên clip không có con non), nên chỉ đặt khi lời dẫn nhắc con non **và** hình có điểm từ 0,35. Không có lời dẫn: không đặt, ghi lý do. Đặt `verified_min_score` trong `animal_rules.json` khi đã kiểm chứng một bộ nhận diện.
- **FEEDING và CONTACT:** lời dẫn xác nhận chỉ là bằng chứng ngữ cảnh. Chưa có bằng chứng hình, nên kế hoạch chỉ ghi **ứng viên** (kèm file gợi ý) trong `narration.candidates`, không tự đặt tiếng.
- Mọi quy tắc nằm trong khối `narration` của từng quy tắc ở `data/animal_rules.json`.

## Xếp chồng tiếng đàn (3 track)
- Khi hình có đàn (từ 3 con; 2 con nếu lời dẫn khẳng định đàn), tiếng kêu thành **nhóm**: 2 đến 3 tiếng KHÁC NHAU bắt đầu cách nhau 1 đến 4 giây, mỗi tiếng một track (`ANIMALS`, `ANIMALS_2`, `ANIMALS_3`) nên chồng lên nhau thay vì cắt nhau. Lớp 3 chỉ khi lời dẫn khẳng định đàn/tiếng kêu **và** hình đếm từ 4 con. Loài chỉ có ít file hoặc một file dài thì dùng cùng file ở điểm vào khác nhau (không bao giờ cùng một đoạn hai lần).
- **Mức âm lượng (cấu hình trong `data/animal_rules.json`, khối `layers`):** ANIMALS -12 dB (tiếng mạnh -10), ANIMALS_2 -15 dB, ANIMALS_3 -16,5 dB (khoảng cho phép -15 đến -18). Đây là mức khởi đầu cần nghe thật để chỉnh.
- **Kiểm soát tổng âm lượng (`sfx/mix.py`, khối `mix`):** với mỗi lúc nhiều lớp phát cùng lúc, ước lượng đỉnh trường hợp xấu nhất và RMS từ đỉnh/RMS đã đo của từng file cộng Level. Đỉnh tổng không vượt -3 dBFS; RMS tổng không vượt tiếng to nhất quá 4 dB và giữ dưới voice (đã đo, sau Level +10 dB) ít nhất 6 dB. Chỉ hạ hoặc bỏ lớp 3 rồi lớp 2, không bao giờ đụng track ANIMALS. Kế hoạch ghi lại những gì đã hạ hoặc bỏ (`mix`).
- **Nền đàn + tiếng nổi (khối `layering.bed`):** trong một **cảnh đàn** (các clip liền nhau, cùng một loài, đều có đàn trong hình, hở nhau không quá 0,5 s) có thể có MỘT nền đàn dài trên `ANIMALS` chạy xuyên cảnh (tối đa 60 s, dừng ở hết cảnh), còn các tiếng kêu nổi bật nằm trên `ANIMALS_2` / `ANIMALS_3`, so le 0 đến 3 giây. Một file là ứng viên làm nền khi nó **đủ dài**: từ 25 s (`bed.min_file_s`), hoặc từ 12 s nếu tên file còn nói là đàn (`name_regex`: group, pack, herd, troop, colony, chorus, multiple, constant), hoặc được liệt kê cho loài đó trong `bed.files`; `bed.exclude` loại file ra. Cảnh phải dài từ 8 s, hình đếm từ 3 con, lời dẫn không phủ định. Không bao giờ kéo một tiếng kêu đơn lẻ thành nền. Nền mặc định -12 dB (`layers.ANIMALS.bed_db`); bộ kiểm soát âm lượng được hạ nền xuống `bed_min_db` (-18 dB), sau khi đã hạ các lớp khác. Một tiếng gầm/kêu khác rơi vào đúng lúc nền chạy được chuyển sang `ANIMALS_2` để chồng lên nền thay vì cắt nền.
- **Tiếng nổi:** một file ngắn phát trọn; file dài phát một đoạn `call_s` (2,5 đến 5 s; 4-5 s của bản dựng tay chỉ là mốc tham khảo) lấy từ giữa file, và có thể kéo tới hết cảnh chứ không chỉ hết clip. Cùng một file ở nhiều lớp chỉ khi đoạn phát hoặc thời điểm khác nhau hơn 1 s; hai cue phát cùng một đoạn cùng lúc thì bỏ cue sau (ghi lý do vào kế hoạch). Không bao giờ quá 3 track. FEEDING / CONTACT vẫn chỉ là ứng viên.
- Tắt nền đàn: `layering.bed.enabled: false`.
- Tắt xếp chồng: `layering.enabled: false` trong quy tắc `herd` (về một track, từng tiếng một như trước).
- **Panel Premiere không đổi:** các lệnh `sfxEnsureTracks`, `sfxPlace`, `sfxRemove` làm việc theo tên vai trò nên chỉ cần thêm hai vai trò mới.

## Cài đặt
- Phân loại ambience mặc định đi kèm app: `backend/app/sfx/data/ambience_overrides.json`; file cùng tên trong `%APPDATA%\WildlifeAIEditor\sfx\` của máy được ưu tiên.
- Thư mục SFX và môi trường phân tích: `PUT /api/v1/sfx/settings` (hoặc đặt biến môi trường `WAE_SFX_PYTHON`). Mặc định môi trường nằm ở `%APPDATA%\WildlifeAIEditor\sfx\env` (tạo bằng `scripts\setup_sfx_env.ps1`, ~6 GB, cần GPU NVIDIA để nhanh: khoảng 4 giây xử lý cho mỗi giây footage).
- File override của bạn: `%APPDATA%\WildlifeAIEditor\sfx\ambience_overrides.json` (và `sfx_overrides.json` cho bước chân).
- Panel Premiere: chạy lại `anm-premiere-panel\install.ps1` rồi khởi động lại Premiere (panel mới có lệnh `sfxReadTracks`, `sfxEnsureTracks`, `sfxPlace`, `sfxRemove`).

## Giới hạn đã biết
- Chưa nhận diện ngày/đêm và địa hình từ hình: mặc định ban ngày, đồng cỏ.
- Nhận diện sư tử con, gầm miệng mở và loài là ước lượng; có thể lệch vài giây hoặc nhầm.
- Chạy/đi bộ ở mức từng sự kiện gần ngẫu nhiên: quyết định theo cả cảnh khi có thể.
- Không có file chân đệm thật: sư tử dùng 3 file thay thế đã chọn, chưa nghe.
- Timeline có hiệu ứng, keyframe, nested, transition, time remapping thì Picture Lock không khóa được → không ghép được.
- Các lệnh panel mới chỉ được thử trên Premiere giả (mock) và qua probe trên Premiere thật ở bản tương đương; lần chạy đầu trên project thật cần bạn xem lại.
