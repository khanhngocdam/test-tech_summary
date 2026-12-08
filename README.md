# Bản Tin Vàng & Kinh Tế

Trang web tĩnh (HTML + CSS + JavaScript thuần) tổng hợp **10 tin tài chính, giá vàng, kinh tế đáng chú ý nhất mỗi sáng** từ các báo điện tử chính thống Việt Nam. Mỗi tin có trích nguồn và đường dẫn bài gốc. Phần tóm tắt do LLM viết. Trang kèm giá vàng SJC, giá vàng thế giới và tỷ giá Vietcombank.

Hệ thống chạy hoàn toàn trên GitHub: **GitHub Actions** crawl và gọi LLM **một lần lúc 08:00 mỗi sáng**, sau đó **GitHub Pages** phục vụ trang tĩnh. Không cần máy chủ hay cơ sở dữ liệu.

```
08:00 (cron) ─► scripts/build_report.py
                 ├─ RSS 12 báo chính thống (config/sources.json)
                 ├─ lọc tin 24h, gom tin trùng, chấm điểm → ~36 ứng viên
                 ├─ lấy trích đoạn bài viết
                 ├─ giá vàng SJC · vàng thế giới · tỷ giá Vietcombank
                 └─ 1 lần gọi LLM (prompts/system_prompt.md) → chọn top 10 + tóm tắt
              ─► data/latest.json, data/archive/YYYY-MM-DD.json, data/index.json
              ─► commit vào repo ─► deploy GitHub Pages
Trình duyệt ─► index.html + assets/app.js đọc data/*.json và hiển thị
```

## Cài đặt lần đầu (khoảng 3 phút)

1. **Thêm API key vào GitHub Secrets.** Không bao giờ ghi key vào code.
   Vào *Settings → Secrets and variables → Actions → New repository secret*:
   - Name: `LLM_API_KEY`
   - Secret: key của cổng AI Netmind
2. **Bật GitHub Pages.** Vào *Settings → Pages → Build and deployment → Source*, chọn **GitHub Actions**.
3. **Chạy thử.** Vào *Actions → "Bản tin sáng & deploy GitHub Pages" → Run workflow*. Khoảng 2–3 phút sau, trang có địa chỉ:
   `https://<tên-tài-khoản>.github.io/<tên-repo>/`

Từ đó, workflow tự chạy lúc 08:00 hằng ngày. Lịch của GitHub có thể trễ vài phút tới vài chục phút khi hệ thống tải cao.

### Biến cấu hình tùy chọn

Đặt trong *Settings → Secrets and variables → Actions → Variables*:

| Biến | Mặc định | Ý nghĩa |
|---|---|---|
| `LLM_BASE_URL` | `https://stream-netmind.viettel.vn/aigw/ai/v1` | Endpoint tương thích OpenAI |
| `LLM_MODELS` | `Qwen/Qwen3.5-122B-A10B-FP8,MiniMax/MiniMax-M3` | Danh sách model, thử lần lượt nếu model trước lỗi |
| `LLM_THINKING` | `1` | `1`: bật chế độ suy luận, chính xác hơn, khoảng 1 phút. `0`: tắt, khoảng 30 giây |

> Key hiện tại chỉ có quyền gọi các model Qwen. Gọi `MiniMax/MiniMax-M3` trả về 403, nên Qwen được đặt làm model chính. Khi key được cấp quyền MiniMax, bạn có thể đổi thứ tự trong `LLM_MODELS`.

## Chạy trên máy

Yêu cầu Python 3.10 trở lên. Không cần cài thư viện.

```bash
cp .env.example .env            # điền LLM_API_KEY vào .env (file này không bị commit)
python scripts/build_report.py  # crawl + gọi LLM, ghi data/
python -m http.server 8000      # mở http://localhost:8000
```

Các tùy chọn khác:

```bash
python scripts/build_report.py --dry-run   # in prompt gửi LLM, không gọi LLM, không ghi file
python scripts/build_report.py --no-llm    # bỏ qua LLM, xếp hạng theo từ khóa
python scripts/build_report.py --hours 36  # mở rộng khung thời gian lấy tin
```

## Tùy biến

- **Nguồn tin:** sửa `config/sources.json` để thêm hoặc bớt báo và RSS, không cần sửa code.
- **System prompt:** sửa `prompts/system_prompt.md`. Prompt quy định cách chọn tin, văn phong, quy tắc chống bịa số liệu, cách xử lý văn bản lạ trong bài báo và định dạng JSON đầu ra.
- **Giờ chạy:** sửa `cron` trong `.github/workflows/daily-report.yml`. Cron tính theo giờ UTC, giờ Việt Nam bằng UTC+7.
- **Giao diện:** `index.html`, `assets/style.css`, `assets/app.js`. Push lên `main` chỉ deploy lại giao diện, không gọi LLM.

## Độ tin cậy

- **Trích nguồn không thể bịa:** LLM chỉ trả về `id` của tin ứng viên. Tên báo, đường dẫn và thời gian đăng được script gắn lại từ dữ liệu RSS gốc.
- **Chống bịa số liệu:** số liệu thị trường được định dạng sẵn kiểu Việt Nam trước khi đưa cho LLM. Prompt bắt buộc chỉ dùng con số có trong dữ liệu đầu vào.
- **Chịu lỗi:** nếu một báo hoặc một nguồn giá lỗi thì bỏ qua nguồn đó. Nếu LLM lỗi hoặc trả JSON hỏng thì thử lại với model khác. Nếu vẫn lỗi, trang vẫn có bản tin xếp hạng theo từ khóa kèm sapo gốc và hiện thông báo. Nếu không thu được bài nào, giữ nguyên bản tin cũ.
- **An toàn hiển thị:** mọi nội dung được gắn bằng `textContent` và chỉ chấp nhận link `http(s)`, tránh chèn mã độc từ dữ liệu bên ngoài.
- **Lưu trữ:** mỗi ngày một file `data/archive/YYYY-MM-DD.json`. Trang có nút xem bản tin các ngày trước. Vì workflow commit dữ liệu mỗi ngày, repo luôn có hoạt động, nên GitHub không tự tắt lịch chạy sau 60 ngày.

## Cấu trúc thư mục

```
├── index.html                    # trang chính
├── assets/style.css, app.js      # giao diện, chế độ sáng/tối
├── data/                         # dữ liệu do workflow sinh ra
├── config/sources.json           # danh sách báo & RSS
├── prompts/system_prompt.md      # system prompt cho LLM
├── scripts/build_report.py       # crawler + gọi LLM (chỉ dùng thư viện chuẩn)
└── .github/workflows/daily-report.yml
```

*Thông tin chỉ để tham khảo, không phải khuyến nghị đầu tư. Bản quyền nội dung thuộc về các cơ quan báo chí được trích dẫn.*
