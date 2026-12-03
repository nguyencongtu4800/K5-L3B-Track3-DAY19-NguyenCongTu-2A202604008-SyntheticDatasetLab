"""Environment Text-to-SQL trên SQLite.

Bốn phần:
  reset(seed)            -> Task (câu hỏi + schema + SQL tham chiếu + 3 snapshot DB)
  action                 -> một câu SQL do model viết (chỉ SELECT)
  step(task, output)     -> chạy câu SQL trên các snapshot, trả verdict
  verify(task, output)   -> PASS/FAIL kèm lý do (code, không cảm giác)
  reference_solution(t)  -> SQL đáp án, dùng để loại task hỏng

Chạy tự kiểm:  python env.py --check 0 60
"""
from __future__ import annotations

import argparse
import random
import re
import sqlite3
from collections import Counter
from dataclasses import dataclass, field
from functools import lru_cache

# ---------------------------------------------------------------- dữ liệu nền
CITIES = ["Hà Nội", "Hồ Chí Minh", "Đà Nẵng", "Hải Phòng", "Cần Thơ", "Huế"]
CATEGORIES = {
    "Điện tử": ["Tai nghe", "Chuột", "Bàn phím", "Loa", "Sạc"],
    "Sách": ["Tiểu thuyết", "Truyện tranh", "Giáo trình", "Từ điển"],
    "Thời trang": ["Áo thun", "Quần jean", "Mũ", "Giày"],
    "Gia dụng": ["Nồi", "Chảo", "Bình nước", "Đèn bàn"],
    "Thể thao": ["Bóng đá", "Vợt", "Thảm yoga", "Găng tay"],
}
STATUSES = ["delivered", "pending", "cancelled"]
HO = ["Nguyễn", "Trần", "Lê", "Phạm", "Hoàng", "Vũ", "Đặng", "Bùi", "Đỗ", "Ngô"]
TEN = ["An", "Bình", "Chi", "Dũng", "Giang", "Hà", "Hùng", "Lan", "Linh", "Minh",
       "Nam", "Ngọc", "Phong", "Quân", "Sơn", "Thảo", "Trang", "Tú", "Vy", "Yến"]

SCHEMA = """CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT, city TEXT, signup_year INTEGER);
CREATE TABLE products (id INTEGER PRIMARY KEY, name TEXT, category TEXT, price INTEGER);
CREATE TABLE orders (id INTEGER PRIMARY KEY, customer_id INTEGER REFERENCES customers(id), order_date TEXT, status TEXT);
CREATE TABLE order_items (order_id INTEGER REFERENCES orders(id), product_id INTEGER REFERENCES products(id), qty INTEGER);"""

N_SNAPSHOTS = 3
MAX_VM_STEPS = 2_000_000  # giới hạn số bước VM của SQLite (thay cho timeout theo giờ, để tất định)


@lru_cache(maxsize=512)
def build_db(snap_seed: int) -> sqlite3.Connection:
    """Sinh một snapshot DB tất định theo snap_seed (cùng schema, khác dữ liệu)."""
    rng = random.Random(snap_seed)
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.executescript(SCHEMA)
    customers = [(i, f"{rng.choice(HO)} {rng.choice(TEN)}", rng.choice(CITIES), rng.randint(2019, 2025))
                 for i in range(1, 41)]
    products, pid = [], 1
    for cat, nouns in CATEGORIES.items():
        for _ in range(5):
            products.append((pid, f"{rng.choice(nouns)} {chr(65 + rng.randrange(26))}{rng.randint(10, 99)}",
                             cat, rng.randint(5, 500) * 10))
            pid += 1
    buyers = rng.sample(range(1, 41), 32)  # 8 khách chưa từng mua
    orders, items = [], []
    for oid in range(1, 121):
        orders.append((oid, rng.choice(buyers),
                       f"{rng.randint(2022, 2025)}-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}",
                       rng.choices(STATUSES, weights=[6, 2, 2])[0]))
        for p in rng.sample(range(1, len(products) + 1), rng.randint(1, 4)):
            items.append((oid, p, rng.randint(1, 5)))
    conn.executemany("INSERT INTO customers VALUES (?,?,?,?)", customers)
    conn.executemany("INSERT INTO products VALUES (?,?,?,?)", products)
    conn.executemany("INSERT INTO orders VALUES (?,?,?,?)", orders)
    conn.executemany("INSERT INTO order_items VALUES (?,?,?)", items)
    conn.commit()
    return conn


# ---------------------------------------------------------------- template câu hỏi
@dataclass(frozen=True)
class Template:
    id: str
    level: int
    question: str
    sql: str
    params: callable
    ordered: bool = False  # True: so đúng thứ tự dòng


REV = "oi.qty * p.price"
TEMPLATES = [
    Template("count_city", 1, "Có bao nhiêu khách hàng ở thành phố {city}?",
             "SELECT COUNT(*) FROM customers WHERE city = '{city}'",
             lambda r: {"city": r.choice(CITIES)}),
    Template("products_cat_price", 1,
             "Liệt kê tên các sản phẩm thuộc danh mục '{cat}' có giá lớn hơn {price}.",
             "SELECT name FROM products WHERE category = '{cat}' AND price > {price}",
             lambda r: {"cat": r.choice(list(CATEGORIES)), "price": r.choice([1000, 2000, 3000])}),
    Template("avg_price", 1,
             "Giá trung bình của các sản phẩm thuộc danh mục '{cat}' là bao nhiêu? Làm tròn 2 chữ số thập phân.",
             "SELECT ROUND(AVG(price), 2) FROM products WHERE category = '{cat}'",
             lambda r: {"cat": r.choice(list(CATEGORIES))}),
    Template("orders_status_city", 2,
             "Có bao nhiêu đơn hàng có trạng thái '{status}' của các khách hàng ở thành phố {city}?",
             "SELECT COUNT(*) FROM orders o JOIN customers c ON c.id = o.customer_id "
             "WHERE o.status = '{status}' AND c.city = '{city}'",
             lambda r: {"status": r.choice(STATUSES), "city": r.choice(CITIES)}),
    Template("qty_cat_delivered", 2,
             "Tổng số lượng (qty) sản phẩm thuộc danh mục '{cat}' trong các đơn hàng có trạng thái 'delivered' là bao nhiêu?",
             "SELECT SUM(oi.qty) FROM order_items oi JOIN products p ON p.id = oi.product_id "
             "JOIN orders o ON o.id = oi.order_id WHERE p.category = '{cat}' AND o.status = 'delivered'",
             lambda r: {"cat": r.choice(list(CATEGORIES))}),
    Template("city_count_since", 2,
             "Với mỗi thành phố, có bao nhiêu khách hàng có signup_year từ {year} trở về sau? "
             "Trả về 2 cột: thành phố, số khách hàng. Bỏ qua thành phố không có khách nào thỏa điều kiện.",
             "SELECT city, COUNT(*) FROM customers WHERE signup_year >= {year} GROUP BY city",
             lambda r: {"year": r.choice([2021, 2022, 2023])}),
    Template("revenue_cat_year", 2,
             "Tính doanh thu (tổng qty * price) theo từng danh mục sản phẩm cho các đơn hàng đặt trong năm {year} "
             "(tính mọi trạng thái). Trả về 2 cột: danh mục, doanh thu.",
             f"SELECT p.category, SUM({REV}) FROM order_items oi JOIN products p ON p.id = oi.product_id "
             "JOIN orders o ON o.id = oi.order_id WHERE substr(o.order_date, 1, 4) = '{year}' GROUP BY p.category",
             lambda r: {"year": r.choice([2022, 2023, 2024, 2025])}),
    Template("customers_more_than_n", 3,
             "Liệt kê tên các khách hàng có nhiều hơn {n} đơn hàng (tính mọi trạng thái).",
             "SELECT c.name FROM customers c JOIN orders o ON o.customer_id = c.id GROUP BY c.id HAVING COUNT(*) > {n}",
             lambda r: {"n": r.choice([4, 5, 6])}),
    Template("top3_products", 3,
             "Liệt kê 3 sản phẩm có tổng doanh thu (qty * price, chỉ tính đơn 'delivered') cao nhất. "
             "Trả về 2 cột: tên sản phẩm, doanh thu; sắp xếp doanh thu giảm dần.",
             f"SELECT p.name, SUM({REV}) AS rev FROM order_items oi JOIN products p ON p.id = oi.product_id "
             "JOIN orders o ON o.id = oi.order_id WHERE o.status = 'delivered' GROUP BY p.id ORDER BY rev DESC LIMIT 3",
             lambda r: {}, ordered=True),
    Template("no_orders", 3, "Liệt kê tên các khách hàng chưa từng có đơn hàng nào.",
             "SELECT name FROM customers WHERE id NOT IN (SELECT customer_id FROM orders)",
             lambda r: {}),
    Template("big_spenders", 3,
             "Có bao nhiêu khách hàng ở thành phố {city} có tổng chi tiêu (qty * price, chỉ tính đơn 'delivered') lớn hơn {amt}?",
             "SELECT COUNT(*) FROM (SELECT c.id FROM customers c JOIN orders o ON o.customer_id = c.id "
             "JOIN order_items oi ON oi.order_id = o.id JOIN products p ON p.id = oi.product_id "
             f"WHERE c.city = '{{city}}' AND o.status = 'delivered' GROUP BY c.id HAVING SUM({REV}) > {{amt}})",
             lambda r: {"city": r.choice(CITIES), "amt": r.choice([10000, 20000, 40000])}),
    # ---- L4: mỗi mẫu có một bẫy cụ thể (thêm sau lượt đo pass rate đầu: 29/33 PASS, task quá dễ)
    # bẫy: đặt điều kiện status ở WHERE thay vì ON làm mất khách 0 đơn; COUNT(*) thay COUNT(o.id) cho ra 1
    Template("cancelled_per_customer", 4,
             "Với MỖI khách hàng ở thành phố {city}, có bao nhiêu đơn hàng trạng thái '{status}'? "
             "Khách không có đơn nào như vậy vẫn phải xuất hiện với số 0. Trả về 2 cột: tên khách hàng, số đơn.",
             "SELECT c.name, COUNT(o.id) FROM customers c LEFT JOIN orders o "
             "ON o.customer_id = c.id AND o.status = '{status}' WHERE c.city = '{city}' GROUP BY c.id",
             lambda r: {"city": r.choice(CITIES), "status": r.choice(["pending", "cancelled"])}),
    # bẫy: so chuỗi ngày '<= YYYY-MM-01' làm mất cả tháng cuối; quên năm
    Template("orders_month_range", 4,
             "Có bao nhiêu đơn hàng (mọi trạng thái) đặt từ đầu tháng {m1} đến hết tháng {m2} năm {year}? "
             "order_date có dạng 'YYYY-MM-DD'.",
             "SELECT COUNT(*) FROM orders WHERE substr(order_date, 1, 7) BETWEEN '{year}-{m1:02d}' AND '{year}-{m2:02d}'",
             lambda r: (lambda m1: {"year": r.choice([2022, 2023, 2024, 2025]), "m1": m1,
                                    "m2": m1 + r.randint(1, 3)})(r.randint(2, 8))),
    # bẫy: chia số nguyên trong SQLite (ra 0), chia cho sai mẫu số
    Template("cancel_rate_city", 4,
             "Trong các đơn hàng của khách ở thành phố {city}, bao nhiêu phần trăm có trạng thái '{status}'? "
             "Trả về một số (ví dụ 12.5 nghĩa là 12.5%), làm tròn 2 chữ số thập phân.",
             "SELECT ROUND(100.0 * SUM(o.status = '{status}') / COUNT(*), 2) FROM orders o "
             "JOIN customers c ON c.id = o.customer_id WHERE c.city = '{city}'",
             lambda r: {"city": r.choice(CITIES), "status": r.choice(["pending", "cancelled"])}),
    # bẫy: AVG theo từng dòng order_items thay vì theo khách hàng
    Template("avg_spend_per_customer", 4,
             "Trung bình MỖI KHÁCH HÀNG ở thành phố {city} chi bao nhiêu (tổng qty * price) cho các đơn 'delivered'? "
             "Chỉ tính khách có ít nhất một đơn 'delivered'. Làm tròn 2 chữ số thập phân.",
             f"SELECT ROUND(AVG(s), 2) FROM (SELECT SUM({REV}) AS s FROM customers c "
             "JOIN orders o ON o.customer_id = c.id JOIN order_items oi ON oi.order_id = o.id "
             "JOIN products p ON p.id = oi.product_id WHERE c.city = '{city}' AND o.status = 'delivered' GROUP BY c.id)",
             lambda r: {"city": r.choice(CITIES)}),
    # bẫy: JOIN rồi lọc năm cho ra trùng dòng (mỗi đơn một dòng); NOT IN thiếu
    Template("bought_y1_not_y2", 4,
             "Liệt kê tên các khách hàng có đặt ít nhất một đơn trong năm {y1} nhưng không đặt đơn nào trong năm {y2} "
             "(tính mọi trạng thái). Mỗi khách hàng đúng một dòng.",
             "SELECT name FROM customers WHERE id IN (SELECT customer_id FROM orders WHERE substr(order_date, 1, 4) = '{y1}') "
             "AND id NOT IN (SELECT customer_id FROM orders WHERE substr(order_date, 1, 4) = '{y2}')",
             lambda r: (lambda y: {"y1": y[0], "y2": y[1]})(r.sample([2022, 2023, 2024, 2025], 2))),
]


# ---------------------------------------------------------------- task
@dataclass
class Task:
    seed: int
    template: str
    level: int
    question: str
    ref_sql: str
    ordered: bool
    snapshots: list[int]
    valid: bool = True
    invalid_reason: str = ""
    prompt: str = field(default="", repr=False)


def snapshot_seeds(seed: int) -> list[int]:
    return [1_000_003 * seed + i for i in range(N_SNAPSHOTS)]


def _sample_rows(conn: sqlite3.Connection, n: int = 3) -> str:
    out = []
    for t in ["customers", "products", "orders", "order_items"]:
        rows = conn.execute(f"SELECT * FROM {t} LIMIT {n}").fetchall()
        out.append(f"{t}: " + "; ".join(str(r) for r in rows))
    return "\n".join(out)


def build_prompt(task: Task) -> str:
    return (f"Cơ sở dữ liệu SQLite có schema sau:\n{SCHEMA}\n\n"
            f"Vài dòng dữ liệu mẫu:\n{_sample_rows(build_db(task.snapshots[0]))}\n\n"
            f"Câu hỏi: {task.question}\n\n"
            "Viết MỘT câu truy vấn SQLite (chỉ SELECT) trả lời câu hỏi. "
            "Chỉ trả về câu SQL trong một khối ```sql ... ```, không giải thích.")


def _task_problem(tpl: Template, sql: str, snaps: list[int]) -> str:
    """Trả về lý do task hỏng, hoặc '' nếu task dùng được."""
    results = []
    for s in snaps:
        rows = build_db(s).execute(sql).fetchall()
        if not rows or all(v in (None, 0) for row in rows for v in row):
            return "empty_or_zero_result"  # đáp án rỗng/0: model đoán bừa cũng trúng
        results.append(_normalize(rows, tpl.ordered))
        if tpl.id == "top3_products":  # hạng 3 và 4 hoà nhau -> top 3 không duy nhất
            full = build_db(s).execute(sql.replace("LIMIT 3", "LIMIT 4")).fetchall()
            if len(full) == 4 and full[2][1] == full[3][1]:
                return "tie_at_cutoff"
    if all(r == results[0] for r in results):
        return "same_result_on_all_snapshots"  # không chống được hardcode
    return ""


TEMPLATE_BY_ID = {t.id: t for t in TEMPLATES}


def reset(seed: int, template: str | None = None) -> Task:
    """Sinh task tất định theo seed. Template xoay vòng theo seed, tham số bốc theo seed.
    Truyền template (id) để dựng lại đúng task của một lượt đã lưu, kể cả khi danh sách template đã đổi."""
    tpl = TEMPLATE_BY_ID[template] if template else TEMPLATES[seed % len(TEMPLATES)]
    rng = random.Random(seed)
    snaps = snapshot_seeds(seed)
    problem = ""
    for _ in range(20):  # thử lại tham số tới khi task hợp lệ
        p = tpl.params(rng)
        sql = tpl.sql.format(**p)
        problem = _task_problem(tpl, sql, snaps)
        if not problem:
            break
    task = Task(seed, tpl.id, tpl.level, tpl.question.format(**p), sql, tpl.ordered, snaps,
                valid=not problem, invalid_reason=problem)
    task.prompt = build_prompt(task)
    return task


def reference_solution(task: Task) -> str:
    return f"```sql\n{task.ref_sql}\n```"


# ---------------------------------------------------------------- verifier
ALLOWED = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE}
DENIED_FUNCS = {"load_extension"}


def _authorizer(action, arg1, arg2, dbname, source):
    if action not in ALLOWED:
        return sqlite3.SQLITE_DENY
    if action == sqlite3.SQLITE_FUNCTION and (arg2 or "").lower() in DENIED_FUNCS:
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK


def extract_sql(output: str | None) -> str:
    if not output:
        return ""
    text = re.sub(r"<think>.*?</think>", "", output, flags=re.S | re.I)
    m = re.search(r"```(?:sql|sqlite)?[ \t]*\n?(.*?)```", text, flags=re.S | re.I)
    sql = m.group(1) if m else text
    sql = sql.strip().rstrip(";").strip()
    return sql


def _strip_comments(sql: str) -> str:
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.S)
    return re.sub(r"--[^\n]*", " ", sql).strip()


def _cell(v):
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        x = round(float(v), 2)
        return 0.0 if x == 0 else x
    return v


def _normalize(rows, ordered: bool):
    rows = [tuple(_cell(v) for v in r) for r in rows]
    return rows if ordered else Counter(rows)  # multiset: giữ số lần trùng


def run_sql(conn: sqlite3.Connection, sql: str):
    steps = {"n": 0}

    def progress():
        steps["n"] += 1
        return 1 if steps["n"] * 1000 > MAX_VM_STEPS else 0

    conn.set_authorizer(_authorizer)
    conn.set_progress_handler(progress, 1000)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.set_authorizer(None)
        conn.set_progress_handler(None, 1000)
        conn.rollback()


def verify(task: Task, output: str | None, snapshots: list[int] | None = None) -> dict:
    """PASS khi câu SQL chỉ đọc, chạy được và cho kết quả giống SQL tham chiếu trên MỌI snapshot."""
    sql = extract_sql(output)
    res = {"passed": False, "reason": "", "sql": sql}
    if not sql:
        res["reason"] = "no_sql"
        return res
    if not re.match(r"(?is)^(select|with)\b", _strip_comments(sql)):
        res["reason"] = "not_select"
        return res
    for i, s in enumerate(snapshots if snapshots is not None else task.snapshots):
        conn = build_db(s)
        want = _normalize(conn.execute(task.ref_sql).fetchall(), task.ordered)
        try:
            rows = run_sql(conn, sql)
        except sqlite3.ProgrammingError as e:
            res["reason"] = "multi_statement" if "one statement" in str(e) else f"sql_error: {e}"
            return res
        except sqlite3.DatabaseError as e:
            msg = str(e)
            if "interrupted" in msg:
                res["reason"] = "timeout"
            elif "not authorized" in msg or "prohibited" in msg:
                res["reason"] = "forbidden_op"
            else:
                res["reason"] = f"sql_error: {msg}"
            return res
        if rows and want and len(rows[0]) != len(next(iter(want))):
            res["reason"] = f"wrong_columns (snapshot {i}: {len(rows[0])} cột, cần {len(next(iter(want)))})"
            return res
        if _normalize(rows, task.ordered) != want:
            res["reason"] = f"wrong_result (snapshot {i})"
            return res
    res["passed"] = True
    res["reason"] = "ok"
    return res


def step(task: Task, output: str | None) -> dict:
    """Một lượt: nhận output của model, trả verdict. Task là one-shot nên step kết thúc luôn."""
    return {"done": True, **verify(task, output)}


# ---------------------------------------------------------------- tự kiểm
def _check(start: int, end: int) -> None:
    valid = invalid = ref_fail = 0
    for seed in range(start, end):
        t = reset(seed)
        if not t.valid:
            invalid += 1
            print(f"seed {seed:4d} {t.template:22s} INVALID ({t.invalid_reason})")
            continue
        valid += 1
        v = verify(t, reference_solution(t))
        if not v["passed"]:
            ref_fail += 1
            print(f"seed {seed:4d} {t.template:22s} REFERENCE FAIL: {v['reason']}")
    print(f"\nseeds {start}..{end - 1}: {valid} hợp lệ, {invalid} bị loại, "
          f"{ref_fail} task mà lời giải tham chiếu FAIL (phải = 0)")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", nargs=2, type=int, metavar=("START", "END"))
    ap.add_argument("--show", type=int, help="in prompt của một seed")
    a = ap.parse_args()
    if a.show is not None:
        t = reset(a.show)
        print(t.prompt, "\n\n-- reference:", t.ref_sql, "\n-- valid:", t.valid, t.invalid_reason)
    else:
        _check(*(a.check or (0, 60)))
