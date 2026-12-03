# Team

LAB 19 · Dataset từ environment của bạn. Nhóm 1–3 người · 105 phút trong buổi · nộp 12:45–13:00.

Hai phần: **environment** (task + verifier) và **dataset** (sinh → chấm → lọc). Nộp ba thứ: code, dataset, README một trang. Cách chấm: [RUBRIC.md](RUBRIC.md).

## Thông tin nhóm

- Tên nhóm (`TenNhom`, không dấu, không khoảng trắng): NguyenCongTu
- Lớp: L3B
- Nơi nộp (repo, notebook hoặc thư mục; hình thức tự do, miễn người khác mở ra và hiểu được): thư mục [`sqlenv/`](sqlenv/) trong repo này, đọc [`sqlenv/README.md`](sqlenv/README.md) trước
- Task nhóm chọn: Text-to-SQL trên SQLite (câu hỏi tiếng Việt về DB bán hàng 4 bảng, verifier chạy SQL trên 3 snapshot DB)

## Thành viên

Họ tên đầy đủ và MSSV của mọi thành viên. Nhóm một người chỉ điền dòng 1; nhóm hai người để trống dòng 3.

Vai do nhóm tự chia theo hai phần của lab:

- **Environment:** task, `reset` / action / `step`, chỗ model làm việc.
- **Verifier:** code trả PASS hoặc FAIL kèm lý do, và một ca đã thử lừa verifier (kết quả, và cách vá nếu lách được).
- **Dataset và README:** số lượt sinh, số giữ, vài mẫu bị loại kèm lý do, giới hạn còn thiếu.

| STT | Họ và tên | MSSV | Vai |
| --: | --------- | ---- | --- |
|   1 | Nguyễn Công Tú | 2A202604008 | Cả ba vai: environment, verifier, dataset và README |

## Cá nhân

Mỗi thành viên tự viết một mục bên dưới (chép mẫu, đổi tiêu đề thành họ tên không dấu và MSSV, ví dụ `## NguyenVanAn-20241234`).

## NguyenCongTu-2A202604008

### Phần việc phụ trách

Làm một mình nên phụ trách cả hai phần.
- Phần 1 (environment, verifier): `sqlenv/env.py`, `sqlenv/redteam.py`.
- Phần 2 (sinh, chấm, lọc): `sqlenv/generate.py`, `sqlenv/filter.py`, `sqlenv/data/`, `sqlenv/README.md`.

### Đóng góp cụ thể

- **Task:** model nhận schema + 3 dòng mẫu mỗi bảng + câu hỏi tiếng Việt, viết một câu SQLite `SELECT`. 16 mẫu câu hỏi, 4 mức (L1 lọc/đếm, L2 JOIN/GROUP BY, L3 HAVING/subquery/top-k, L4 mẫu có bẫy). Mỗi task chấm trên 3 snapshot DB khác dữ liệu.
- **Verifier kiểm:** có SQL, chỉ `SELECT`/`WITH`, đúng một câu lệnh, chỉ đọc (authorizer của SQLite chặn ghi, `ATTACH`, `PRAGMA`, `load_extension`), giới hạn bước VM, đúng số cột, kết quả trùng SQL tham chiếu trên cả 3 snapshot (so multiset, top-3 so cả thứ tự).
- **Ca đã thử lừa:** hardcode đáp án đọc từ snapshot 0. Bản verifier chỉ chấm 1 snapshot thì lọt (PASS). Vá bằng cách chấm trên 3 snapshot và loại task có kết quả giống nhau trên cả 3, sau đó ca này FAIL `wrong_result`. Tổng 21 ca trong `redteam.py`, verifier chấm đúng cả 21. Lỗ còn lại, chưa vá: viết `>=` thay `>` vẫn PASS khi không snapshot nào có giá trị đúng bằng ngưỡng.
- **Dataset:** sinh 48 lượt (16 task × 3, model `liquid/lfm-3-1.7b:free`, 4096 token), 39 PASS / 9 FAIL, giữ 31 sau khi bỏ trùng. Loại 9 lượt: 8 `truncated` (model hết token khi đang suy luận, chưa viết SQL) và 1 `wrong_result` (viết `> 2023` thay cho "từ 2023"). Lần chạy đầu với 1024 token cho 23/33 lượt rỗng vì bị cắt, nên đã thêm nhãn `truncated` để tách "hết token" khỏi "viết sai", rồi chạy lại với 4096 token.
- **AI coding assistant:** có dùng Claude Code để hỗ trợ gợi ý viết code, phát hiện lỗi cắt token, thêm nhãn `truncated`, các mẫu L4 và README.

### Bằng chứng

- Commit nộp bài: `9a2e3df` (code, dataset, README, TEAM.md).
- Code và dữ liệu: [`sqlenv/`](sqlenv/). Lượt sinh gốc: `sqlenv/data/runs.jsonl` (48 dòng), lần chạy 1024 token: `sqlenv/data/runs_maxtok1024.jsonl` (33 dòng).
- Tính lại số sinh, số giữ, số loại (không cần API):
  ```bash
  cd sqlenv
  python filter.py        # 48 lượt, 39 PASS, giữ 31, loại 9 -> data/stats.json
  python redteam.py       # 21 ca, 0 ca chấm khác mong đợi
  python env.py --check 0 80   # 80/80 task hợp lệ, lời giải tham chiếu PASS cả 80
  ```
- Phần chưa làm: chỉ thử một model; các bẫy L4 chưa bẫy được model lần nào (chi tiết trong mục Giới hạn của README).
