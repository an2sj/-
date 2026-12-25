import os
import sqlite3
import hashlib
import hmac
import secrets
from datetime import datetime
from io import BytesIO
from typing import Optional

from fastapi import FastAPI, Request, Form, HTTPException, Response
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment

app = FastAPI(title="نظام إدارة الغازات الطبية - تجمع جازان الصحي")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("DB_PATH", os.path.join(BASE_DIR, "mgms.db"))
SECRET_KEY = os.environ.get("SECRET_KEY", "jhc-mgms-secret-2026")

app.mount("/static", StaticFiles(directory=os.path.join(BASE_DIR, "static")), name="static")
templates = Jinja2Templates(directory=os.path.join(BASE_DIR, "templates"))


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def hash_password(password: str) -> str:
    salt = "pmnh_mgms_salt"
    return hashlib.sha256(f"{salt}:{password}".encode("utf-8")).hexdigest()


def sign_token(user_id: int) -> str:
    sig = hmac.new(SECRET_KEY.encode(), str(user_id).encode(), hashlib.sha256).hexdigest()[:24]
    return f"{user_id}.{sig}"


def verify_token(token: Optional[str]) -> Optional[int]:
    if not token or "." not in token:
        return None
    uid_str, sig = token.split(".", 1)
    expected = hmac.new(SECRET_KEY.encode(), uid_str.encode(), hashlib.sha256).hexdigest()[:24]
    if hmac.compare_digest(sig, expected):
        try:
            return int(uid_str)
        except ValueError:
            return None
    return None


def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def init_db():
    conn = get_db()
    cur = conn.cursor()

    cur.execute("""
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        mobile TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL,
        role TEXT NOT NULL DEFAULT 'requester',
        department TEXT NOT NULL,
        active INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS inventory (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        gas_name TEXT NOT NULL,
        gas_code TEXT NOT NULL,
        cylinder_size TEXT NOT NULL,
        full_count INTEGER NOT NULL DEFAULT 0,
        empty_count INTEGER NOT NULL DEFAULT 0,
        min_threshold INTEGER NOT NULL DEFAULT 5,
        updated_at TEXT NOT NULL
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS requests (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        request_code TEXT UNIQUE NOT NULL,
        requester_name TEXT NOT NULL,
        requester_mobile TEXT NOT NULL,
        department TEXT NOT NULL,
        location TEXT NOT NULL,
        floor TEXT DEFAULT '',
        barcode TEXT DEFAULT '',
        gas_name TEXT NOT NULL,
        cylinder_size TEXT NOT NULL,
        quantity INTEGER NOT NULL DEFAULT 1,
        request_type TEXT NOT NULL DEFAULT 'تبديل أسطوانة',
        priority TEXT NOT NULL DEFAULT 'عادي',
        notes TEXT DEFAULT '',
        status TEXT NOT NULL DEFAULT 'جديد',
        assigned_to TEXT DEFAULT '',
        cylinder_serial TEXT DEFAULT '',
        tech_notes TEXT DEFAULT '',
        created_at TEXT NOT NULL,
        accepted_at TEXT DEFAULT '',
        completed_at TEXT DEFAULT ''
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS inventory_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        gas_name TEXT NOT NULL,
        cylinder_size TEXT NOT NULL,
        action_type TEXT NOT NULL,
        quantity INTEGER NOT NULL,
        note TEXT DEFAULT '',
        by_user TEXT NOT NULL,
        created_at TEXT NOT NULL
    )
    """)

    # Seed default users if empty
    cur.execute("SELECT COUNT(*) FROM users")
    if cur.fetchone()[0] == 0:
        default_pw = hash_password(os.environ.get("ADMIN_PASSWORD", "123456"))
        seed_users = [
            ("مدير النظام", "0500000001", default_pw, "admin", "تقنية المعلومات", 1, now_str()),
            ("م. أحمد دغريري", "0500000002", default_pw, "engineer", "الشؤون الهندسية - الميكانيكا", 1, now_str()),
            ("مشرف الغازات الطبية", "0500000003", default_pw, "supervisor", "قسم الميكانيكا - الغازات الطبية", 1, now_str()),
            ("فني غازات طبية", "0500000004", default_pw, "technician", "قسم الميكانيكا - الغازات الطبية", 1, now_str()),
        ]
        cur.executemany(
            "INSERT INTO users (name, mobile, password_hash, role, department, active, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            seed_users,
        )

    # Seed default inventory if empty
    cur.execute("SELECT COUNT(*) FROM inventory")
    if cur.fetchone()[0] == 0:
        seed_inv = [
            ("أكسجين طبي (O₂)", "O2", "كبيرة (J / 50L)", 30, 8, 10, now_str()),
            ("أكسجين طبي (O₂)", "O2", "متوسطة (E / 10L)", 22, 5, 8, now_str()),
            ("أكسجين طبي (O₂)", "O2", "صغيرة / محمولة (D)", 18, 4, 6, now_str()),
            ("هواء طبي (Medical Air)", "AIR", "كبيرة (J / 50L)", 14, 3, 5, now_str()),
            ("ثاني أكسيد الكربون (CO₂)", "CO2", "كبيرة (J / 50L)", 10, 2, 4, now_str()),
            ("نيتروجين (N₂)", "N2", "كبيرة (J / 50L)", 12, 2, 4, now_str()),
            ("أكسيد النيتروز (N₂O)", "N2O", "كبيرة (J / 50L)", 8, 2, 3, now_str()),
        ]
        cur.executemany(
            "INSERT INTO inventory (gas_name, gas_code, cylinder_size, full_count, empty_count, min_threshold, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            seed_inv,
        )

    conn.commit()
    conn.close()


@app.on_event("startup")
def startup_event():
    init_db()


def get_current_user(request: Request):
    token = request.cookies.get("mgms_session")
    uid = verify_token(token)
    if not uid:
        return None
    conn = get_db()
    user = conn.execute("SELECT * FROM users WHERE id = ? AND active = 1", (uid,)).fetchone()
    conn.close()
    return dict(user) if user else None


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    user = get_current_user(request)
    return templates.TemplateResponse("index.html", {"request": request, "user": user})


@app.get("/order", response_class=HTMLResponse)
async def quick_order_page(request: Request, dept: str = "", loc: str = "", floor: str = "", code: str = ""):
    user = get_current_user(request)
    return templates.TemplateResponse(
        "index.html",
        {
            "request": request,
            "user": user,
            "quick_mode": True,
            "prefill": {"dept": dept, "loc": loc, "floor": floor, "code": code},
        },
    )


# ==================== AUTH API ====================
@app.post("/api/login")
async def api_login(request: Request, response: Response):
    body = await request.json()
    mobile = (body.get("mobile") or "").strip()
    password = body.get("password") or ""
    conn = get_db()
    user = conn.execute("SELECT * FROM users WHERE mobile = ?", (mobile,)).fetchone()
    conn.close()
    if not user or user["password_hash"] != hash_password(password):
        return JSONResponse({"ok": False, "error": "رقم الجوال أو كلمة المرور غير صحيحة"}, status_code=401)
    if not user["active"]:
        return JSONResponse({"ok": False, "error": "حسابك بانتظار التفعيل من مدير النظام أو المشرف"}, status_code=403)

    res = JSONResponse({
        "ok": True,
        "user": {
            "id": user["id"],
            "name": user["name"],
            "mobile": user["mobile"],
            "role": user["role"],
            "department": user["department"],
        },
    })
    res.set_cookie("mgms_session", sign_token(user["id"]), httponly=True, max_age=60 * 60 * 24 * 14, samesite="lax")
    return res


@app.post("/api/register")
async def api_register(request: Request):
    body = await request.json()
    name = (body.get("name") or "").strip()
    mobile = (body.get("mobile") or "").strip()
    password = body.get("password") or ""
    department = (body.get("department") or "").strip()
    role = body.get("role") or "requester"

    if not name or not mobile or not password or not department:
        return JSONResponse({"ok": False, "error": "يرجى إكمال جميع الحقول المطلوبة"}, status_code=400)
    if role not in ("requester", "technician", "supervisor", "engineer"):
        role = "requester"

    conn = get_db()
    exists = conn.execute("SELECT id FROM users WHERE mobile = ?", (mobile,)).fetchone()
    if exists:
        conn.close()
        return JSONResponse({"ok": False, "error": "رقم الجوال مسجل مسبقاً"}, status_code=400)

    conn.execute(
        "INSERT INTO users (name, mobile, password_hash, role, department, active, created_at) VALUES (?, ?, ?, ?, ?, 0, ?)",
        (name, mobile, hash_password(password), role, department, now_str()),
    )
    conn.commit()
    conn.close()
    return {"ok": True, "message": "تم إنشاء الحساب بنجاح، بانتظار التفعيل من مدير النظام"}


@app.post("/api/logout")
async def api_logout():
    res = JSONResponse({"ok": True})
    res.delete_cookie("mgms_session")
    return res


@app.get("/api/me")
async def api_me(request: Request):
    user = get_current_user(request)
    if not user:
        return {"ok": False, "user": None}
    return {
        "ok": True,
        "user": {
            "id": user["id"],
            "name": user["name"],
            "mobile": user["mobile"],
            "role": user["role"],
            "department": user["department"],
        },
    }


# ==================== REQUESTS API ====================
@app.get("/api/requests")
async def list_requests(request: Request, status: str = "", mobile: str = ""):
    user = get_current_user(request)
    conn = get_db()
    query = "SELECT * FROM requests WHERE 1=1"
    params = []

    if status:
        query += " AND status = ?"
        params.append(status)

    if user and user["role"] == "requester":
        query += " AND requester_mobile = ?"
        params.append(user["mobile"])
    elif not user:
        if not mobile:
            conn.close()
            return {"ok": True, "requests": []}
        query += " AND requester_mobile = ?"
        params.append(mobile.strip())

    query += " ORDER BY CASE priority WHEN 'طارئ' THEN 1 WHEN 'عاجل' THEN 2 ELSE 3 END, id DESC"
    rows = [dict(r) for r in conn.execute(query, params).fetchall()]
    conn.close()
    return {"ok": True, "requests": rows}


@app.post("/api/requests")
async def create_request(request: Request):
    user = get_current_user(request)
    body = await request.json()

    requester_name = (body.get("requester_name") or (user["name"] if user else "")).strip()
    requester_mobile = (body.get("requester_mobile") or (user["mobile"] if user else "")).strip()
    department = (body.get("department") or (user["department"] if user else "")).strip()
    location = (body.get("location") or "").strip()
    floor = (body.get("floor") or "").strip()
    barcode = (body.get("barcode") or "").strip()
    gas_name = (body.get("gas_name") or "").strip()
    cylinder_size = (body.get("cylinder_size") or "كبيرة (J / 50L)").strip()
    quantity = max(1, int(body.get("quantity") or 1))
    request_type = (body.get("request_type") or "تبديل أسطوانة").strip()
    priority = (body.get("priority") or "عادي").strip()
    notes = (body.get("notes") or "").strip()

    if not requester_name or not requester_mobile or not department or not location or not gas_name:
        return JSONResponse({"ok": False, "error": "يرجى تعبئة الاسم، الجوال، القسم، الموقع، ونوع الغاز"}, status_code=400)

    code = f"GAS-{datetime.now().strftime('%m%d')}-{secrets.randbelow(900) + 100}"
    conn = get_db()
    conn.execute(
        """INSERT INTO requests
        (request_code, requester_name, requester_mobile, department, location, floor, barcode,
         gas_name, cylinder_size, quantity, request_type, priority, notes, status, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'جديد', ?)""",
        (
            code, requester_name, requester_mobile, department, location, floor, barcode,
            gas_name, cylinder_size, quantity, request_type, priority, notes, now_str(),
        ),
    )
    conn.commit()
    conn.close()
    return {"ok": True, "request_code": code}


@app.post("/api/requests/{req_id}/status")
async def update_request_status(req_id: int, request: Request):
    user = get_current_user(request)
    if not user or user["role"] == "requester":
        return JSONResponse({"ok": False, "error": "غير مصرح لك بهذا الإجراء"}, status_code=403)

    body = await request.json()
    action = body.get("action")
    cylinder_serial = (body.get("cylinder_serial") or "").strip()
    tech_notes = (body.get("tech_notes") or "").strip()

    conn = get_db()
    req = conn.execute("SELECT * FROM requests WHERE id = ?", (req_id,)).fetchone()
    if not req:
        conn.close()
        return JSONResponse({"ok": False, "error": "الطلب غير موجود"}, status_code=404)

    if action == "accept":
        conn.execute(
            "UPDATE requests SET status = 'قيد التنفيذ', assigned_to = ?, accepted_at = ? WHERE id = ?",
            (user["name"], now_str(), req_id),
        )
    elif action == "complete":
        conn.execute(
            """UPDATE requests SET status = 'مكتمل', assigned_to = COALESCE(NULLIF(assigned_to, ''), ?),
               cylinder_serial = ?, tech_notes = ?, completed_at = ? WHERE id = ?""",
            (user["name"], cylinder_serial, tech_notes, now_str(), req_id),
        )
        # Update inventory automatically
        inv = conn.execute(
            "SELECT * FROM inventory WHERE gas_name = ? AND cylinder_size = ?",
            (req["gas_name"], req["cylinder_size"]),
        ).fetchone()
        if inv:
            qty = req["quantity"]
            new_full = max(0, inv["full_count"] - qty)
            new_empty = inv["empty_count"] + (qty if "تبديل" in req["request_type"] else 0)
            conn.execute(
                "UPDATE inventory SET full_count = ?, empty_count = ?, updated_at = ? WHERE id = ?",
                (new_full, new_empty, now_str(), inv["id"]),
            )
            conn.execute(
                "INSERT INTO inventory_logs (gas_name, cylinder_size, action_type, quantity, note, by_user, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (req["gas_name"], req["cylinder_size"], "صرف لقسم", qty, f"طلب {req['request_code']} - {req['department']}", user["name"], now_str()),
            )
    elif action == "cancel":
        conn.execute(
            "UPDATE requests SET status = 'ملغى', tech_notes = ?, completed_at = ? WHERE id = ?",
            (tech_notes, now_str(), req_id),
        )

    conn.commit()
    conn.close()
    return {"ok": True}


# ==================== INVENTORY API ====================
@app.get("/api/inventory")
async def get_inventory():
    conn = get_db()
    items = [dict(r) for r in conn.execute("SELECT * FROM inventory ORDER BY id ASC").fetchall()]
    logs = [dict(r) for r in conn.execute("SELECT * FROM inventory_logs ORDER BY id DESC LIMIT 20").fetchall()]
    conn.close()
    return {"ok": True, "inventory": items, "logs": logs}


@app.post("/api/inventory/adjust")
async def adjust_inventory(request: Request):
    user = get_current_user(request)
    if not user or user["role"] == "requester":
        return JSONResponse({"ok": False, "error": "غير مصرح"}, status_code=403)

    body = await request.json()
    inv_id = int(body.get("id"))
    op = body.get("op")  # refill_from_supplier | return_empty_to_supplier | adjust
    qty = max(1, int(body.get("quantity") or 1))
    note = (body.get("note") or "").strip()

    conn = get_db()
    inv = conn.execute("SELECT * FROM inventory WHERE id = ?", (inv_id,)).fetchone()
    if not inv:
        conn.close()
        return JSONResponse({"ok": False, "error": "الصنف غير موجود"}, status_code=404)

    full_c = inv["full_count"]
    empty_c = inv["empty_count"]
    action_label = "تعديل مخزون"

    if op == "refill_from_supplier":
        full_c += qty
        action_label = "توريد أسطوانات ممتلئة"
    elif op == "return_empty_to_supplier":
        empty_c = max(0, empty_c - qty)
        action_label = "تسليم أسطوانات فارغة للمورد"
    elif op == "add_empty":
        empty_c += qty
        action_label = "استلام أسطوانة فارغة من قسم"

    conn.execute(
        "UPDATE inventory SET full_count = ?, empty_count = ?, updated_at = ? WHERE id = ?",
        (full_c, empty_c, now_str(), inv_id),
    )
    conn.execute(
        "INSERT INTO inventory_logs (gas_name, cylinder_size, action_type, quantity, note, by_user, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (inv["gas_name"], inv["cylinder_size"], action_label, qty, note, user["name"], now_str()),
    )
    conn.commit()
    conn.close()
    return {"ok": True}


# ==================== USERS API ====================
@app.get("/api/users")
async def list_users(request: Request):
    user = get_current_user(request)
    if not user or user["role"] not in ("admin", "engineer", "supervisor"):
        return JSONResponse({"ok": False, "error": "غير مصرح"}, status_code=403)
    conn = get_db()
    users = [dict(r) for r in conn.execute("SELECT id, name, mobile, role, department, active, created_at FROM users ORDER BY id DESC").fetchall()]
    conn.close()
    return {"ok": True, "users": users}


@app.post("/api/users/{uid}/toggle")
async def toggle_user(uid: int, request: Request):
    user = get_current_user(request)
    if not user or user["role"] not in ("admin", "engineer", "supervisor"):
        return JSONResponse({"ok": False, "error": "غير مصرح"}, status_code=403)
    conn = get_db()
    target = conn.execute("SELECT active FROM users WHERE id = ?", (uid,)).fetchone()
    if target:
        new_val = 0 if target["active"] else 1
        conn.execute("UPDATE users SET active = ? WHERE id = ?", (new_val, uid))
        conn.commit()
    conn.close()
    return {"ok": True}


# ==================== EXPORT EXCEL ====================
@app.get("/api/export/excel")
async def export_excel(request: Request):
    user = get_current_user(request)
    if not user or user["role"] == "requester":
        raise HTTPException(status_code=403, detail="غير مصرح")

    conn = get_db()
    reqs = conn.execute("SELECT * FROM requests ORDER BY id DESC").fetchall()
    invs = conn.execute("SELECT * FROM inventory ORDER BY id ASC").fetchall()
    conn.close()

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "سجل طلبات الغازات"
    ws.sheet_view.rightToLeft = True

    headers = [
        "رقم الطلب", "التاريخ والوقت", "القسم", "الموقع / الغرفة", "نوع الغاز",
        "حجم الأسطوانة", "الكمية", "نوع الطلب", "الأولوية", "الحالة",
        "مقدم الطلب", "رقم التواصل", "الفني المنفذ", "رقم الأسطوانة", "وقت الإنجاز"
    ]
    ws.append(headers)
    header_fill = PatternFill("solid", fgColor="0F5C4D")
    header_font = Font(color="FFFFFF", bold=True)
    for cell in ws[1]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center")

    for r in reqs:
        ws.append([
            r["request_code"], r["created_at"], r["department"], r["location"], r["gas_name"],
            r["cylinder_size"], r["quantity"], r["request_type"], r["priority"], r["status"],
            r["requester_name"], r["requester_mobile"], r["assigned_to"], r["cylinder_serial"], r["completed_at"]
        ])

    ws2 = wb.create_sheet("المخزون الحالي")
    ws2.sheet_view.rightToLeft = True
    ws2.append(["نوع الغاز", "حجم الأسطوانة", "الممتلئة", "الفارغة", "الحد الأدنى", "آخر تحديث"])
    for cell in ws2[1]:
        cell.fill = header_fill
        cell.font = header_font
    for i in invs:
        ws2.append([i["gas_name"], i["cylinder_size"], i["full_count"], i["empty_count"], i["min_threshold"], i["updated_at"]])

    stream = BytesIO()
    wb.save(stream)
    stream.seek(0)
    filename = f"MGMS_JHC_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
    return StreamingResponse(
        stream,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )
