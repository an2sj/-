import csv
import io
import os
import sqlite3
from datetime import datetime
from typing import Optional

from fastapi import FastAPI, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.templating import Jinja2Templates

DB_PATH = os.environ.get("DB_PATH", "mgms_jhc.db")
LOGO_PATH = "jazan_health_logo.jpg.JPG"

app = FastAPI(title="MGMS - Jazan Health Cluster")
templates = Jinja2Templates(directory="templates")

SESSIONS = {}


def get_db():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_db()
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            mobile TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL,
            department TEXT NOT NULL,
            role TEXT NOT NULL,
            active INTEGER DEFAULT 1
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS inventory (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            gas_name TEXT NOT NULL,
            cylinder_size TEXT NOT NULL,
            full_count INTEGER DEFAULT 0,
            empty_count INTEGER DEFAULT 0,
            min_threshold INTEGER DEFAULT 5
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS inventory_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            gas_name TEXT,
            cylinder_size TEXT,
            action_type TEXT,
            quantity INTEGER,
            note TEXT,
            by_user TEXT,
            created_at TEXT
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            request_code TEXT UNIQUE NOT NULL,
            department TEXT NOT NULL,
            location TEXT NOT NULL,
            gas_name TEXT NOT NULL,
            cylinder_size TEXT NOT NULL,
            quantity INTEGER DEFAULT 1,
            request_type TEXT DEFAULT 'تبديل أسطوانة',
            priority TEXT DEFAULT 'عادي',
            requester_name TEXT NOT NULL,
            requester_mobile TEXT NOT NULL,
            notes TEXT,
            floor TEXT,
            barcode TEXT,
            status TEXT DEFAULT 'جديد',
            assigned_to TEXT,
            cylinder_serial TEXT,
            tech_notes TEXT,
            created_at TEXT,
            completed_at TEXT
        )
    """)

    seed_users = [
        ("مدير النظام", "0500000001", "123456", "إدارة التشغيل والصيانة", "admin", 1),
        ("مهندس الغازات الطبية", "0500000002", "123456", "قسم الميكانيكا - الغازات الطبية", "engineer", 1),
        ("مشرف الغازات الطبية", "0500000003", "123456", "قسم الميكانيكا - الغازات الطبية", "supervisor", 1),
        ("فني غازات طبية", "0500000004", "123456", "قسم الميكانيكا - الغازات الطبية", "technician", 1),
    ]
    for u in seed_users:
        cur.execute("INSERT OR IGNORE INTO users (name, mobile, password, department, role, active) VALUES (?, ?, ?, ?, ?, ?)", u)

    if cur.execute("SELECT COUNT(*) FROM inventory").fetchone()[0] == 0:
        seed_inv = [
            ("أكسجين طبي (O₂)", "كبيرة (J / 50L)", 30, 10, 8),
            ("أكسجين طبي (O₂)", "متوسطة (E / 10L)", 25, 8, 6),
            ("أكسجين طبي (O₂)", "صغيرة / محمولة (D)", 20, 5, 5),
            ("هواء طبي (Medical Air)", "كبيرة (J / 50L)", 15, 4, 4),
            ("ثاني أكسيد الكربون (CO₂)", "متوسطة (E / 10L)", 12, 3, 3),
            ("نيتروجين (N₂)", "كبيرة (J / 50L)", 10, 2, 3),
            ("أكسيد النيتروز (N₂O)", "كبيرة (J / 50L)", 8, 2, 2),
        ]
        cur.executemany(
            "INSERT INTO inventory (gas_name, cylinder_size, full_count, empty_count, min_threshold) VALUES (?, ?, ?, ?, ?)",
            seed_inv,
        )

    conn.commit()
    conn.close()


init_db()


def get_current_user(request: Request):
    token = request.cookies.get("mgms_token")
    if not token or token not in SESSIONS:
        return None
    uid = SESSIONS[token]
    conn = get_db()
    row = conn.execute("SELECT id, name, mobile, department, role, active FROM users WHERE id = ?", (uid,)).fetchone()
    conn.close()
    if not row or not row["active"]:
        return None
    return dict(row)


@app.get("/", response_class=HTMLResponse)
@app.get("/order", response_class=HTMLResponse)
async def home(request: Request):
    return templates.TemplateResponse("index.html", {"request": request})


@app.get("/static/jazan_health_logo.jpg")
@app.get("/jazan_health_logo.jpg.JPG")
async def serve_logo():
    for candidate in (LOGO_PATH, "static/jazan_health_logo.jpg", "jazan_health_logo.jpg"):
        if os.path.exists(candidate):
            return FileResponse(candidate, media_type="image/jpeg")
    return Response(status_code=404)


@app.get("/api/me")
async def api_me(request: Request):
    user = get_current_user(request)
    return {"ok": True, "user": user}


@app.post("/api/login")
async def api_login(request: Request, response: Response):
    data = await request.json()
    mobile = (data.get("mobile") or "").strip()
    password = data.get("password") or ""
    conn = get_db()
    user = conn.execute("SELECT * FROM users WHERE mobile = ? AND password = ?", (mobile, password)).fetchone()
    conn.close()
    if not user:
        return JSONResponse({"ok": False, "error": "بيانات الدخول غير صحيحة"}, status_code=401)
    if not user["active"]:
        return JSONResponse({"ok": False, "error": "الحساب غير مفعل بعد"}, status_code=403)
    token = f"{user['id']}-{datetime.utcnow().timestamp()}"
    SESSIONS[token] = user["id"]
    resp = JSONResponse({
        "ok": True,
        "user": {
            "id": user["id"],
            "name": user["name"],
            "mobile": user["mobile"],
            "department": user["department"],
            "role": user["role"],
        },
    })
    resp.set_cookie("mgms_token", token, httponly=True, samesite="lax")
    return resp


@app.post("/api/register")
async def api_register(request: Request):
    data = await request.json()
    name = (data.get("name") or "").strip()
    mobile = (data.get("mobile") or "").strip()
    password = data.get("password") or ""
    department = (data.get("department") or "قسم الميكانيكا - الغازات الطبية").strip()
    role = data.get("role") or "technician"
    if not name or not mobile or not password:
        return JSONResponse({"ok": False, "error": "أكمل الحقول المطلوبة"})
    conn = get_db()
    try:
        conn.execute(
            "INSERT INTO users (name, mobile, password, department, role, active) VALUES (?, ?, ?, ?, ?, 0)",
            (name, mobile, password, department, role),
        )
        conn.commit()
    except sqlite3.IntegrityError:
        conn.close()
        return JSONResponse({"ok": False, "error": "رقم الجوال مسجل مسبقاً"})
    conn.close()
    return {"ok": True, "message": "تم تسجيل الحساب وبانتظار تفعيل المشرف"}


@app.post("/api/logout")
async def api_logout(request: Request):
    token = request.cookies.get("mgms_token")
    if token in SESSIONS:
        del SESSIONS[token]
    resp = JSONResponse({"ok": True})
    resp.delete_cookie("mgms_token")
    return resp


@app.post("/api/requests")
async def create_request(request: Request):
    data = await request.json()
    required = ["department", "location", "gas_name", "cylinder_size", "requester_name", "requester_mobile"]
    for f in required:
        if not (str(data.get(f) or "").strip()):
            return JSONResponse({"ok": False, "error": "يرجى تعبئة جميع الحقول المطلوبة"})

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    code = f"JHC-{datetime.now().strftime('%m%d%H%M%S')}"
    qty = max(1, int(data.get("quantity") or 1))

    conn = get_db()
    conn.execute(
        """
        INSERT INTO requests (
            request_code, department, location, gas_name, cylinder_size, quantity,
            request_type, priority, requester_name, requester_mobile, notes,
            floor, barcode, status, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'جديد', ?)
        """,
        (
            code,
            data["department"].strip(),
            data["location"].strip(),
            data["gas_name"].strip(),
            data["cylinder_size"].strip(),
            qty,
            (data.get("request_type") or "تبديل أسطوانة").strip(),
            (data.get("priority") or "عادي").strip(),
            data["requester_name"].strip(),
            data["requester_mobile"].strip(),
            (data.get("notes") or "").strip(),
            (data.get("floor") or "").strip(),
            (data.get("barcode") or "").strip(),
            now_str,
        ),
    )
    conn.commit()
    conn.close()
    return {"ok": True, "request_code": code}


@app.get("/api/requests")
async def list_requests(mobile: Optional[str] = None, status: Optional[str] = None):
    conn = get_db()
    sql = "SELECT * FROM requests WHERE 1=1"
    params = []
    if mobile:
        sql += " AND requester_mobile = ?"
        params.append(mobile.strip())
    if status:
        sql += " AND status = ?"
        params.append(status.strip())
    sql += " ORDER BY id DESC"
    rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
    conn.close()
    return {"ok": True, "requests": rows}


@app.post("/api/requests/{req_id}/status")
async def update_request_status(req_id: int, request: Request):
    user = get_current_user(request)
    if not user:
        return JSONResponse({"ok": False, "error": "يلزم تسجيل الدخول"}, status_code=401)
    data = await request.json()
    action = data.get("action")
    conn = get_db()
    req = conn.execute("SELECT * FROM requests WHERE id = ?", (req_id,)).fetchone()
    if not req:
        conn.close()
        return JSONResponse({"ok": False, "error": "الطلب غير موجود"}, status_code=404)

    if action == "accept":
        conn.execute("UPDATE requests SET status = 'قيد التنفيذ', assigned_to = ? WHERE id = ?", (user["name"], req_id))
    elif action == "complete":
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
        serial = (data.get("cylinder_serial") or "").strip()
        notes = (data.get("tech_notes") or "").strip()
        conn.execute(
            "UPDATE requests SET status = 'مكتمل', assigned_to = COALESCE(assigned_to, ?), cylinder_serial = ?, tech_notes = ?, completed_at = ? WHERE id = ?",
            (user["name"], serial, notes, now_str, req_id),
        )
        inv = conn.execute(
            "SELECT * FROM inventory WHERE gas_name = ? AND cylinder_size = ?",
            (req["gas_name"], req["cylinder_size"]),
        ).fetchone()
        if inv:
            new_full = max(0, inv["full_count"] - req["quantity"])
            new_empty = inv["empty_count"] + req["quantity"]
            conn.execute("UPDATE inventory SET full_count = ?, empty_count = ? WHERE id = ?", (new_full, new_empty, inv["id"]))
            conn.execute(
                "INSERT INTO inventory_logs (gas_name, cylinder_size, action_type, quantity, note, by_user, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (req["gas_name"], req["cylinder_size"], "تسليم طلب", req["quantity"], req["request_code"], user["name"], now_str),
            )
    elif action == "cancel":
        conn.execute("UPDATE requests SET status = 'ملغى' WHERE id = ?", (req_id,))
    else:
        conn.close()
        return JSONResponse({"ok": False, "error": "إجراء غير معروف"})

    conn.commit()
    conn.close()
    return {"ok": True}


@app.get("/api/inventory")
async def get_inventory():
    conn = get_db()
    inv = [dict(r) for r in conn.execute("SELECT * FROM inventory ORDER BY id").fetchall()]
    logs = [dict(r) for r in conn.execute("SELECT * FROM inventory_logs ORDER BY id DESC LIMIT 30").fetchall()]
    conn.close()
    return {"ok": True, "inventory": inv, "logs": logs}


@app.post("/api/inventory/adjust")
async def adjust_inventory(request: Request):
    user = get_current_user(request)
    if not user:
        return JSONResponse({"ok": False, "error": "يلزم تسجيل الدخول"}, status_code=401)
    data = await request.json()
    inv_id = int(data.get("id"))
    op = data.get("op")
    qty = max(1, int(data.get("quantity") or 1))
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")

    conn = get_db()
    row = conn.execute("SELECT * FROM inventory WHERE id = ?", (inv_id,)).fetchone()
    if not row:
        conn.close()
        return JSONResponse({"ok": False, "error": "الصنف غير موجود"})

    if op == "refill_from_supplier":
        conn.execute("UPDATE inventory SET full_count = full_count + ? WHERE id = ?", (qty, inv_id))
        label = "توريد ممتلئة"
    elif op == "return_empty_to_supplier":
        conn.execute("UPDATE inventory SET empty_count = MAX(0, empty_count - ?) WHERE id = ?", (qty, inv_id))
        label = "تسليم فارغة للمورد"
    else:
        conn.close()
        return JSONResponse({"ok": False, "error": "عملية غير مدعومة"})

    conn.execute(
        "INSERT INTO inventory_logs (gas_name, cylinder_size, action_type, quantity, note, by_user, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (row["gas_name"], row["cylinder_size"], label, qty, "", user["name"], now_str),
    )
    conn.commit()
    conn.close()
    return {"ok": True}


@app.get("/api/users")
async def list_users(request: Request):
    user = get_current_user(request)
    if not user or user["role"] not in ("admin", "engineer", "supervisor"):
        return JSONResponse({"ok": False, "error": "غير مصرح"}, status_code=403)
    conn = get_db()
    users = [dict(r) for r in conn.execute("SELECT id, name, mobile, department, role, active FROM users ORDER BY id").fetchall()]
    conn.close()
    return {"ok": True, "users": users}


@app.post("/api/users/{uid}/toggle")
async def toggle_user(uid: int, request: Request):
    user = get_current_user(request)
    if not user or user["role"] not in ("admin", "engineer", "supervisor"):
        return JSONResponse({"ok": False, "error": "غير مصرح"}, status_code=403)
    conn = get_db()
    conn.execute("UPDATE users SET active = CASE WHEN active = 1 THEN 0 ELSE 1 END WHERE id = ?", (uid,))
    conn.commit()
    conn.close()
    return {"ok": True}


@app.get("/api/export/excel")
async def export_excel():
    conn = get_db()
    rows = conn.execute("SELECT * FROM requests ORDER BY id DESC").fetchall()
    conn.close()

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["الكود", "القسم", "الموقع", "الغاز", "الحجم", "الكمية", "الأولوية", "الحالة", "الطالب", "الجوال", "الفني", "تاريخ الطلب", "تاريخ التسليم"])
    for r in rows:
        writer.writerow([
            r["request_code"], r["department"], r["location"], r["gas_name"], r["cylinder_size"],
            r["quantity"], r["priority"], r["status"], r["requester_name"], r["requester_mobile"],
            r["assigned_to"] or "", r["created_at"], r["completed_at"] or "",
        ])

    content = ("\ufeff" + buf.getvalue()).encode("utf-8-sig")
    return StreamingResponse(
        io.BytesIO(content),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=mgms_jhc_requests.csv"},
    )
