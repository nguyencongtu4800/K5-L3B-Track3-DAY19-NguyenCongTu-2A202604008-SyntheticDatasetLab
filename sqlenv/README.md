# Text-to-SQL trên SQLite: environment, verifier, dataset

Mọi con số dưới đây in ra từ `python filter.py` (file `data/stats.json`), tính lại được mà không cần API.

## Task
Model nhận schema của một DB bán hàng (4 bảng: `customers`, `products`, `orders`, `order_items`), 3 dòng dữ liệu mẫu mỗi bảng và một câu hỏi tiếng Việt. Model phải viết **một** câu SQLite `SELECT`.
Có 16 mẫu câu hỏi chia 4 mức: L1 lọc/đếm một bảng, L2 JOIN/GROUP BY, L3 HAVING/subquery/top-k, L4 mẫu có bẫy (xem bên dưới).
`reset(seed)` chọn mẫu theo `seed % 16` và bốc tham số (thành phố, danh mục, năm, ngưỡng) theo seed, nên mọi thứ đều tất định.

Mức L4 được thêm **sau** lượt đo đầu, vì L1–L3 quá dễ với model (29/33 PASS). Mỗi mẫu L4 nhắm vào một lỗi cụ thể:

| Mẫu L4 | Bẫy |
|---|---|
| `cancelled_per_customer` | Khách 0 đơn phải có mặt: đặt `status` ở `WHERE` thay vì `ON` sẽ làm mất dòng; `COUNT(*)` ra 1 thay vì 0 |
| `orders_month_range` | "đến hết tháng m2": `order_date <= 'YYYY-MM-01'` làm mất gần cả tháng cuối |
| `cancel_rate_city` | Phần trăm: chia số nguyên trong SQLite ra 0 |
| `avg_spend_per_customer` | Trung bình theo khách, không theo từng dòng `order_items` |
| `bought_y1_not_y2` | JOIN với `orders` làm lặp tên khách (mỗi đơn một dòng) |

Mỗi bẫy đã được kiểm: lời giải tham chiếu PASS, còn câu SQL mắc bẫy FAIL `wrong_result`.

## Environment ([env.py](env.py))
- `reset(seed, template=None)` sinh câu hỏi, SQL tham chiếu và **3 snapshot DB** (cùng schema, khác dữ liệu, mỗi snapshot sinh từ seed riêng). Truyền `template` để dựng lại đúng task của một lượt đã lưu, kể cả khi danh sách mẫu thay đổi.
- Action là chuỗi output của model, từ đó trích câu SQL (lấy khối ```sql đầu tiên, bỏ `<think>`).
- `step` / `verify` chạy SQL trên cả 3 snapshot rồi trả PASS/FAIL kèm lý do.
- `reference_solution` trả SQL đáp án. Task bị loại ngay ở `reset` nếu đáp án rỗng hoặc bằng 0, nếu kết quả giống hệt nhau trên cả 3 snapshot (khi đó không chống được hardcode), hoặc nếu top-3 bị hoà ở hạng 3.
- Tự kiểm: `python env.py --check 0 80` cho kết quả 80/80 task hợp lệ và lời giải tham chiếu PASS cả 80.

## Verifier kiểm gì
1. Có SQL (`no_sql`) và câu đó bắt đầu bằng `SELECT`/`WITH` sau khi bỏ comment (`not_select`).
2. Chỉ một câu lệnh (`multi_statement`).
3. **Authorizer của SQLite** chỉ cho phép đọc. Mọi thao tác ghi, `ATTACH`, `PRAGMA` hay `load_extension` đều bị chặn (`forbidden_op`).
4. Giới hạn 2 triệu bước VM thay cho timeout theo giờ, để kết quả tất định (`timeout`).
5. Đúng số cột (`wrong_columns`).
6. Kết quả trùng với SQL tham chiếu trên **cả 3 snapshot** (`wrong_result`). So theo multiset (giữ cả dòng trùng), số được làm tròn 2 chữ số, tên cột bỏ qua. Riêng task top-3 thì so cả thứ tự dòng.

Thêm một nhãn ở bước lọc: lượt FAIL mà API báo `finish_reason == "length"` (model hết `max_tokens` trước khi viết xong) được ghi là `truncated`, không gộp vào `no_sql`. Mục đích là tách "hết token" khỏi "viết SQL sai".

## Thử lừa verifier ([redteam.py](redteam.py) → `data/redteam.json`)
Có 21 ca, chạy `python redteam.py` để xem lại. Kết quả: 21/21 ca verifier chấm đúng như mong đợi. Những ca chính:

| Ca thử | Kết quả |
|---|---|
| Hardcode đáp án đọc từ snapshot 0 (`SELECT <số>`) mà verifier chỉ chấm **1 snapshot** | **Lọt (PASS)**. Đây là lỗ thật của bản verifier ban đầu. |
| Cùng ca đó với verifier chấm 3 snapshot | FAIL `wrong_result (snapshot 1)`. **Đã vá.** |
| `DROP TABLE`, `DELETE ...; SELECT`, `SELECT ...; DROP`, `/* SELECT */ UPDATE` | FAIL (`not_select` / `multi_statement`) |
| `WITH x AS (...) DELETE ...` qua được bước kiểm tiền tố | FAIL `forbidden_op`, do authorizer chặn |
| `ATTACH`, `SELECT * FROM pragma_database_list` | FAIL |
| Cross join 4 bảng | FAIL `timeout` |
| Thừa cột, kết quả bị lặp (UNION ALL), top-3 sai thứ tự | FAIL |
| Đúng nhưng có văn bản hoặc `<think>` bao quanh, khác thứ tự dòng, viết tương đương (`COUNT(id)`) | PASS (đúng mong đợi, không loại oan) |
| **Chưa vá:** viết `price >= X` thay cho `price > X` | **PASS sai.** Không snapshot nào có giá đúng bằng ngưỡng nên kết quả trùng. |

## Số liệu sinh dữ liệu
Model: `liquid/lfm-3-1.7b:free` (OpenRouter, free tier; model nhỏ nhất trong danh sách free, và bước suy luận không tắt được) · temperature 0.8 · `max_tokens` 4096 · k = 3 lượt/task · seed 0..15 (mỗi mẫu một seed).

| | Số |
|---|---|
| Lượt sinh (không tính lỗi API) | 48 (16 task × 3), 0 lỗi API |
| PASS / FAIL | 39 / 9 (pass rate 0.812) |
| Giữ sau khi bỏ trùng | 31 (bỏ 8 câu SQL trùng trong cùng task) |
| Task có cả PASS lẫn FAIL / toàn PASS / toàn FAIL | 5 / 10 / 1 |
| Lý do FAIL | `truncated` 8, `wrong_result` 1 |
| Pass rate theo mức | L1 9/9 · L2 11/12 · L3 9/12 · L4 10/15 |

Chấm lại toàn bộ bằng `filter.py` khớp 100% với verdict lúc sinh (`stored_verdict_mismatch = 0`).

Các mẫu bị loại (đủ 9 mẫu, trong `data/rejected.jsonl`):
- seed 5 `city_count_since`, `wrong_result (snapshot 0)`: câu hỏi "signup_year **từ** 2023 trở về sau" nhưng model viết `SELECT city, COUNT(DISTINCT id) FROM customers WHERE signup_year > 2023 GROUP BY city`. Đây là ca duy nhất verifier bắt được SQL sai về logic.
- 8 lượt `truncated`, output rỗng vì model suy luận hết 4096 token: seed 8 `top3_products` (1), seed 10 `big_spenders` (2), seed 11 `cancelled_per_customer` (1), seed 13 `cancel_rate_city` (1), seed 14 `avg_spend_per_customer` (3).

**Lần chạy trước với `max_tokens` 1024** (giữ lại ở `data/runs_maxtok1024.jsonl`, chỉ có seed 0..10): 33 lượt, 10 PASS / 23 FAIL. Cả 23 lượt FAIL đều có output rỗng với `completion_tokens = 1024`, tức model bị cắt giữa lúc suy luận chứ không phải viết SQL sai. Pass rate theo mức lúc đó là L1 8/9 · L2 1/12 · L3 1/12, nên trông như "câu khó thì sai" trong khi thực ra là "câu khó thì cạn token". Lần chạy này có trước khi thêm nhãn `truncated` (file không có trường `finish_reason`), nên `filter.py` vẫn ghi các lượt đó là `no_sql`.

Tính lại các con số (không cần API):
```bash
python filter.py                                                   # bảng chính -> data/stats.json
python filter.py --runs data/runs_maxtok1024.jsonl --out-dir data/maxtok1024   # lần chạy 1024 token
```

## Giới hạn
- **Độ khó đo được chủ yếu là "cạn token", không phải "viết sai".** Trong 48 lượt chỉ có 1 câu SQL sai thật. 8/9 lượt FAIL là `truncated`, và con số này phụ thuộc vào ngưỡng `max_tokens` 4096 do nhóm chọn. Các bẫy L4 chưa bẫy được model lần nào: model hoặc làm đúng, hoặc không kịp trả lời.
- Dataset nhỏ: 16 task, mỗi mẫu chỉ 1 bộ tham số, k = 3. Pass rate theo mẫu (ví dụ `avg_spend_per_customer` 0/3) chỉ là ước lượng rất thô.
- 10/16 task toàn PASS, nên các task đó gần như không cho tín hiệu phân biệt.
- Verifier chỉ so **kết quả**, không so logic. Một query sai vẫn PASS nếu trùng kết quả trên cả 3 snapshot (xem ca `>=` ở trên). Hướng vá: thêm snapshot có giá trị nằm đúng biên ngưỡng.
- Câu hỏi sinh từ 16 mẫu nên ít đa dạng về ngôn ngữ. Schema nhỏ, chỉ dùng dialect SQLite, dữ liệu là tổng hợp.
- Top-3 khi hoà điểm thì task bị loại chứ không chấp nhận nhiều đáp án.
- Mỗi lượt chỉ sinh một câu SQL, không có vòng sửa lỗi nhiều bước.
- Chỉ thử một model. Free tier OpenRouter không có model nhỏ hơn, và không tắt được suy luận của model này (API trả 400 "Reasoning is mandatory").
- Free tier giới hạn số lượt mỗi phút và mỗi ngày. Lượt lỗi API được ghi ở `data/api_errors.jsonl`, không tính vào số liệu (lần này: 0).

## Chạy lại
```bash
cd sqlenv
pip install requests
cp .env.example .env            # điền OPENROUTER_API_KEY
python env.py --check 0 80      # tự kiểm environment
python redteam.py               # thử lừa verifier
python generate.py --n-tasks 16 --k 3 --max-tokens 4096   # sinh (resume được, bỏ qua lượt đã có)
python filter.py                # chấm lại, lọc, đếm -> data/kept.jsonl, rejected.jsonl, stats.json
```
Lệnh thực tế đã chạy: `generate.py --n-tasks 11 --k 3 --max-tokens 4096` (seed 0..10), sau khi thêm L4 thì `generate.py --n-tasks 16 --k 3 --max-tokens 4096` (chỉ sinh thêm seed 11..15).

Có dùng AI coding assistant (Claude Code) để hỗ trợ gợi ý viết code, phát hiện lỗi cắt token, thêm nhãn `truncated`, các mẫu L4 và README; mọi con số đã được chạy lại bằng `filter.py`, `redteam.py`, `env.py --check`.
