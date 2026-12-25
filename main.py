import csv
import io
import os
import sqlite3
from datetime import datetime
from typing import Optional

from fastapi import FastAPI, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.templating import Jinja2Templates

try:
    import psycopg
    from psycopg.rows import dict_row
except ImportError:
    psycopg = None
    dict_row = None

DATABASE_URL = (os.environ.get("DATABASE_URL") or "").strip()
DB_PATH = os.environ.get("DB_PATH", "mgms_jhc.db")
LOGO_PATH = "jazan_health_logo.jpg.JPG"

ADMIN_NAME = (os.environ.get("ADMIN_NAME") or "مدير النظام").strip()
ADMIN_MOBILE = (os.environ.get("ADMIN_MOBILE") or "0500000001").strip()
ADMIN_PASSWORD = (os.environ.get("ADMIN_PASSWORD") or "123456").strip()

USE_PG = bool(DATABASE_URL and DATABASE_URL.startswith(("postgres://", "postgresql://")))

app = FastAPI(title="MGMS - Jazan Health Cluster")
templates = Jinja2Templates(directory="templates")

SESSIONS = {}


class DBAdapter:
    def __init__(self, conn, is_pg: bool):
        self.conn = conn
        self.is_pg = is_pg

    def _sql(self, query: str) -> str:
        return query.replace("?", "%s") if self.is_pg else query

    def execute(self, query: str, params=()):
        sql = self._sql(query)
        if self.is_pg:
            cur = self.conn.cursor(row_factory=dict_row)
            cur.execute(sql, params)
            return cur
        return self.conn.execute(sql, params)

    def executemany(self, query: str, seq_of_params):
        sql = self._sql(query)
        if self.is_pg:
            cur = self.conn.cursor()
            cur.executemany(sql, seq_of_params)
            return cur
        return self.conn.executemany(sql, seq_of_params)

    def commit(self):
        self.conn.commit()

    def close(self):
        self.conn.close()


def get_db() -> DBAdapter:
    if USE_PG:
        if psycopg is None:
            raise RuntimeError("ثبّت psycopg[binary] في requirements.txt لاستخدام PostgreSQL")
        conn = psycopg.connect(DATABASE_URL, autocommit=False)
        return DBAdapter(conn, True)
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return DBAdapter(conn, False)


def init_db():
    db = get_db()
    if USE_PG:
        db.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id SERIAL PRIMARY KEY,
                name TEXT NOT NULL,
                mobile TEXT UNIQUE NOT NULL,
                password TEXT NOT NULL,
                department TEXT NOT NULL,
                role TEXT NOT NULL,
                active INTEGER DEFAULT 0
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS inventory (
                id SERIAL PRIMARY KEY,
                gas_name TEXT NOT NULL,
                cylinder_size TEXT NOT NULL,
                full_count INTEGER DEFAULT 0,
                empty_count INTEGER DEFAULT 0,
                min_threshold INTEGER DEFAULT 5
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS inventory_logs (
                id SERIAL PRIMARY KEY,
                gas_name TEXT,
                cylinder_size TEXT,
                action_type TEXT,
                quantity INTEGER,
                note TEXT,
                by_user TEXT,
                created_at TEXT
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS requests (
                id SERIAL PRIMARY KEY,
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
                assigned_tech_id INTEGER,
                cylinder_serial TEXT,
                tech_notes TEXT,
                created_at TEXT,
                completed_at TEXT
            )
        """)
    else:
        db.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                mobile TEXT UNIQUE NOT NULL,
                password TEXT NOT NULL,
                department TEXT NOT NULL,
                role TEXT NOT NULL,
                active INTEGER DEFAULT 0
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS inventory (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                gas_name TEXT NOT NULL,
                cylinder_size TEXT NOT NULL,
                full_count INTEGER DEFAULT 0,
                empty_count INTEGER DEFAULT 0,
                min_threshold INTEGER DEFAULT 5
            )
        """)
        db.execute("""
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
        db.execute("""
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
                assigned_tech_id INTEGER,
                cylinder_serial TEXT,
                tech_notes TEXT,
                created_at TEXT,
                completed_at TEXT
            )
        """)

    # مزامنة/إنشاء حساب المدير من متغيرات البيئة
    existing_admin = db.execute("SELECT id FROM users WHERE mobile = ?", (ADMIN_MOBILE,)).fetchone()
    if existing_admin:
        db.execute(
            "UPDATE users SET name = ?, password = ?, role = 'admin', active = 1 WHERE mobile = ?",
            (ADMIN_NAME, ADMIN_PASSWORD, ADMIN_MOBILE),
        )
    else:
        db.execute(
            "INSERT INTO users (name, mobile, password, department, role, active) VALUES (?, ?, ?, ?, 'admin', 1)",
            (ADMIN_NAME, ADMIN_MOBILE, ADMIN_PASSWORD, "إدارة التشغيل والصيانة"),
        )

    seed_users = [
        ("مهندس الغازات الطبية", "0500000002", "123456", "قسم الميكانيكا - الغازات الطبية", "engineer", 1),
        ("مشرف الغازات الطبية", "0500000003", "123456", "قسم الميكانيكا - الغازات الطبية", "supervisor", 1),
        ("فني غازات طبية", "0500000004", "123456", "قسم الميكانيكا - الغازات الطبية", "technician", 1),
    ]
    for u in seed_users:
        if USE_PG:
            db.execute(
                "INSERT INTO users (name, mobile, password, department, role, active) VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (mobile) DO NOTHING",
                u,
            )
        else:
            db.execute(
                "INSERT OR IGNORE INTO users (name, mobile, password, department, role, active) VALUES (?, ?, ?, ?, ?, ?)",
                u,
            )

    cnt = db.execute("SELECT COUNT(*) AS c FROM inventory").fetchone()
    count_val = cnt["c"] if USE_PG else cnt[0]
    if count_val == 0:
        seed_inv = [
            ("أكسجين طبي (O₂)", "كبيرة (J / 50L)", 30, 10, 8),
            ("أكسجين طبي (O₂)", "متوسطة (E / 10L)", 25, 8, 6),
            ("أكسجين طبي (O₂)", "صغيرة / محمولة (D)", 20, 5, 5),
            ("هواء طبي (Medical Air)", "كبيرة (J / 50L)", 15, 4, 4),
            ("ثاني أكسيد الكربون (CO₂)", "متوسطة (E / 10L)", 12, 3, 3),
            ("نيتروجين (N₂)", "كبيرة (J / 50L)", 10, 2, 3),
            ("أكسيد النيتروز (N₂O)", "كبيرة (J / 50L)", 8, 2, 2),
        ]
        db.executemany(
            "INSERT INTO inventory (gas_name, cylinder_size, full_count, empty_count, min_threshold) VALUES (?, ?, ?, ?, ?)",
            seed_inv,
        )

    db.commit()
    db.close()


init_db()


def get_current_user(request: Request):
    token = request.cookies.get("mgms_token")
    if not token or token not in SESSIONS:
        return None
    uid = SESSIONS[token]
    db = get_db()
    row = db.execute(
        "SELECT id, name, mobile, department, role, active FROM users WHERE id = ?",
        (uid,),
    ).fetchone()
    db.close()
    if not row or not row["active"]:
        return None
    return dict(row)


@app.get("/", response_class=HTMLResponse)
@app.get("/order", response_class=HTMLResponse)
@app.get("/report", response_class=HTMLResponse)
async def home(request: Request):
    return templates.TemplateResponse(request, "index.html")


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
async def api_login(request: Request):
    data = await request.json()
    mobile = (data.get("mobile") or "").strip()
    password = data.get("password") or ""
    db = get_db()
    user = db.execute(
        "SELECT * FROM users WHERE mobile = ? AND password = ?",
        (mobile, password),
    ).fetchone()
    db.close()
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
    password = data.get("password") or "123456"
    department = (data.get("department") or "قسم الميكانيكا - الغازات الطبية").strip()
    role = data.get("role") or "technician"
    if role not in ("admin", "engineer", "supervisor", "technician", "nurse"):
        role = "technician"
    if not name or not mobile:
        return JSONResponse({"ok": False, "error": "أدخل الاسم ورقم الجوال"})
    db = get_db()
    exists = db.execute("SELECT id FROM users WHERE mobile = ?", (mobile,)).fetchone()
    if exists:
        db.close()
        return JSONResponse({"ok": False, "error": "رقم الجوال مسجل مسبقاً"})
    db.execute(
        "INSERT INTO users (name, mobile, password, department, role, active) VALUES (?, ?, ?, ?, ?, 0)",
        (name, mobile, password, department, role),
    )
    db.commit()
    db.close()
    return {"ok": True, "message": "تم تسجيل الحساب وبانتظار تفعيل المدير"}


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
    try:
        qty = max(1, int(data.get("quantity") or 1))
    except (ValueError, TypeError):
        qty = 1

    db = get_db()
    db.execute(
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
    db.commit()
    db.close()
    return {"ok": True, "request_code": code}


@app.get("/api/requests")
async def list_requests(request: Request, mobile: Optional[str] = None, status: Optional[str] = None):
    user = get_current_user(request)
    db = get_db()
    sql = "SELECT * FROM requests WHERE 1=1"
    params = []

    if user and user["role"] == "technician":
        sql += " AND (assigned_tech_id = ? OR assigned_to = ? OR (assigned_tech_id IS NULL AND status = 'جديد'))"
        params.extend([user["id"], user["name"]])
    elif not user or (user and user["role"] == "nurse"):
        if mobile:
            sql += " AND requester_mobile = ?"
            params.append(mobile.strip())
        elif user:
            sql += " AND requester_mobile = ?"
            params.append(user["mobile"])
    else:
        if mobile:
            sql += " AND requester_mobile = ?"
            params.append(mobile.strip())

    if status:
        sql += " AND status = ?"
        params.append(status.strip())
    sql += " ORDER BY id DESC"
    rows = [dict(r) for r in db.execute(sql, params).fetchall()]
    db.close()
    return {"ok": True, "requests": rows}


@app.get("/api/technicians")
async def list_technicians(request: Request):
    user = get_current_user(request)
    if not user or user["role"] not in ("admin", "engineer", "supervisor"):
        return JSONResponse({"ok": False, "error": "غير مصرح"}, status_code=403)
    db = get_db()
    techs = db.execute(
        "SELECT id, name, mobile, department, active FROM users WHERE role = 'technician' AND active = 1 ORDER BY name"
    ).fetchall()
    result = []
    for t in techs:
        row = db.execute(
            "SELECT COUNT(*) AS c FROM requests WHERE assigned_tech_id = ? AND status IN ('جديد', 'موجّه', 'قيد التنفيذ')",
            (t["id"],),
        ).fetchone()
        active_cnt = row["c"] if USE_PG else row[0]
        item = dict(t)
        item["active_load"] = active_cnt
        item["availability"] = "متاح" if active_cnt == 0 else "مشغول"
        result.append(item)
    db.close()
    return {"ok": True, "technicians": result}


@app.post("/api/requests/{req_id}/assign")
async def assign_request(req_id: int, request: Request):
    user = get_current_user(request)
    if not user or user["role"] not in ("admin", "engineer", "supervisor"):
        return JSONResponse({"ok": False, "error": "التوجيه متاح للمدير والمهندس فقط"}, status_code=403)
    data = await request.json()
    tech_id = data.get("tech_id")
    if not tech_id:
        return JSONResponse({"ok": False, "error": "اختر فني أولاً"})
    db = get_db()
    tech = db.execute(
        "SELECT id, name FROM users WHERE id = ? AND role = 'technician' AND active = 1",
        (int(tech_id),),
    ).fetchone()
    if not tech:
        db.close()
        return JSONResponse({"ok": False, "error": "الفني غير موجود أو غير مفعل"}, status_code=404)
    req = db.execute("SELECT status FROM requests WHERE id = ?", (req_id,)).fetchone()
    if not req:
        db.close()
        return JSONResponse({"ok": False, "error": "الطلب غير موجود"}, status_code=404)
    new_status = "قيد التنفيذ" if req["status"] == "قيد التنفيذ" else "موجّه"
    db.execute(
        "UPDATE requests SET assigned_tech_id = ?, assigned_to = ?, status = ? WHERE id = ?",
        (tech["id"], tech["name"], new_status, req_id),
    )
    db.commit()
    db.close()
    return {"ok": True, "assigned_to": tech["name"]}


@app.post("/api/requests/{req_id}/status")
async def update_request_status(req_id: int, request: Request):
    user = get_current_user(request)
    if not user:
        return JSONResponse({"ok": False, "error": "يلزم تسجيل الدخول"}, status_code=401)
    data = await request.json()
    action = data.get("action")
    db = get_db()
    req = db.execute("SELECT * FROM requests WHERE id = ?", (req_id,)).fetchone()
    if not req:
        db.close()
        return JSONResponse({"ok": False, "error": "الطلب غير موجود"}, status_code=404)

    if action == "accept":
        db.execute(
            "UPDATE requests SET status = 'قيد التنفيذ', assigned_tech_id = COALESCE(assigned_tech_id, ?), assigned_to = ? WHERE id = ?",
            (user["id"], user["name"], req_id),
        )
    elif action == "complete":
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
        serial = (data.get("cylinder_serial") or "").strip()
        notes = (data.get("tech_notes") or "").strip()
        db.execute(
            "UPDATE requests SET status = 'مكتمل', assigned_tech_id = COALESCE(assigned_tech_id, ?), assigned_to = COALESCE(assigned_to, ?), cylinder_serial = ?, tech_notes = ?, completed_at = ? WHERE id = ?",
            (user["id"], user["name"], serial, notes, now_str, req_id),
        )
        inv = db.execute(
            "SELECT * FROM inventory WHERE gas_name = ? AND cylinder_size = ?",
            (req["gas_name"], req["cylinder_size"]),
        ).fetchone()
        if inv:
            new_full = max(0, inv["full_count"] - req["quantity"])
            new_empty = inv["empty_count"] + req["quantity"]
            db.execute("UPDATE inventory SET full_count = ?, empty_count = ? WHERE id = ?", (new_full, new_empty, inv["id"]))
            db.execute(
                "INSERT INTO inventory_logs (gas_name, cylinder_size, action_type, quantity, note, by_user, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (req["gas_name"], req["cylinder_size"], "تسليم طلب", req["quantity"], req["request_code"], user["name"], now_str),
            )
    elif action == "cancel":
        db.execute("UPDATE requests SET status = 'ملغى' WHERE id = ?", (req_id,))
    else:
        db.close()
        return JSONResponse({"ok": False, "error": "إجراء غير معروف"})

    db.commit()
    db.close()
    return {"ok": True}


@app.get("/api/inventory")
async def get_inventory():
    db = get_db()
    inv = [dict(r) for r in db.execute("SELECT * FROM inventory ORDER BY id").fetchall()]
    logs = [dict(r) for r in db.execute("SELECT * FROM inventory_logs ORDER BY id DESC LIMIT 30").fetchall()]
    db.close()
    return {"ok": True, "inventory": inv, "logs": logs}


@app.post("/api/inventory/adjust")
async def adjust_inventory(request: Request):
    user = get_current_user(request)
    if not user or user["role"] not in ("admin", "engineer", "supervisor"):
        return JSONResponse({"ok": False, "error": "غير مصرح"}, status_code=403)
    data = await request.json()
    inv_id = int(data.get("id"))
    op = data.get("op")
    qty = max(1, int(data.get("quantity") or 1))
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")

    db = get_db()
    row = db.execute("SELECT * FROM inventory WHERE id = ?", (inv_id,)).fetchone()
    if not row:
        db.close()
        return JSONResponse({"ok": False, "error": "الصنف غير موجود"})

    if op == "refill_from_supplier":
        db.execute("UPDATE inventory SET full_count = full_count + ? WHERE id = ?", (qty, inv_id))
        label = "توريد ممتلئة"
    elif op == "return_empty_to_supplier":
        db.execute("UPDATE inventory SET empty_count = GREATEST(0, empty_count - ?) WHERE id = ?", (qty, inv_id)) if USE_PG else db.execute("UPDATE inventory SET empty_count = MAX(0, empty_count - ?) WHERE id = ?", (qty, inv_id))
        label = "تسليم فارغة للمورد"
    else:
        db.close()
        return JSONResponse({"ok": False, "error": "عملية غير مدعومة"})

    db.execute(
        "INSERT INTO inventory_logs (gas_name, cylinder_size, action_type, quantity, note, by_user, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (row["gas_name"], row["cylinder_size"], label, qty, "", user["name"], now_str),
    )
    db.commit()
    db.close()
    return {"ok": True}


@app.get("/api/users")
async def list_users(request: Request):
    user = get_current_user(request)
    if not user or user["role"] not in ("admin", "engineer", "supervisor"):
        return JSONResponse({"ok": False, "error": "غير مصرح"}, status_code=403)
    db = get_db()
    users = [dict(r) for r in db.execute("SELECT id, name, mobile, department, role, active FROM users ORDER BY id").fetchall()]
    db.close()
    return {"ok": True, "users": users}


@app.post("/api/users/create")
async def create_user_by_admin(request: Request):
    user = get_current_user(request)
    if not user or user["role"] not in ("admin", "engineer"):
        return JSONResponse({"ok": False, "error": "غير مصرح"}, status_code=403)
    data = await request.json()
    name = (data.get("name") or "").strip()
    mobile = (data.get("mobile") or "").strip()
    password = (data.get("password") or "123456").strip()
    department = (data.get("department") or "قسم الميكانيكا - الغازات الطبية").strip()
    role = data.get("role") or "technician"
    active = 1 if data.get("active", True) else 0
    if not name or not mobile:
        return JSONResponse({"ok": False, "error": "أدخل الاسم ورقم الجوال"})
    db = get_db()
    exists = db.execute("SELECT id FROM users WHERE mobile = ?", (mobile,)).fetchone()
    if exists:
        db.close()
        return JSONResponse({"ok": False, "error": "رقم الجوال مسجل مسبقاً"})
    db.execute(
        "INSERT INTO users (name, mobile, password, department, role, active) VALUES (?, ?, ?, ?, ?, ?)",
        (name, mobile, password, department, role, active),
    )
    db.commit()
    db.close()
    return {"ok": True}


@app.post("/api/users/{uid}/update")
async def update_user_role(uid: int, request: Request):
    user = get_current_user(request)
    if not user or user["role"] not in ("admin", "engineer"):
        return JSONResponse({"ok": False, "error": "غير مصرح"}, status_code=403)
    data = await request.json()
    role = data.get("role")
    active = 1 if data.get("active") else 0
    if role not in ("admin", "engineer", "supervisor", "technician", "nurse"):
        return JSONResponse({"ok": False, "error": "دور غير صالح"})
    if uid == user["id"] and (role != user["role"] or active != 1):
        return JSONResponse({"ok": False, "error": "لا يمكنك تغيير رتبتك أو تعطيل حسابك بنفسك"})

    db = get_db()
    target = db.execute("SELECT role, active FROM users WHERE id = ?", (uid,)).fetchone()
    if target and target["role"] == "admin" and target["active"] == 1 and (role != "admin" or active != 1):
        cnt_row = db.execute("SELECT COUNT(*) AS c FROM users WHERE role = 'admin' AND active = 1").fetchone()
        admin_cnt = cnt_row["c"] if USE_PG else cnt_row[0]
        if admin_cnt <= 1:
            db.close()
            return JSONResponse({"ok": False, "error": "يجب بقاء مدير نظام نشط واحد على الأقل"})

    db.execute("UPDATE users SET role = ?, active = ? WHERE id = ?", (role, active, uid))
    db.commit()
    db.close()
    return {"ok": True}


@app.post("/api/users/{uid}/toggle")
async def toggle_user(uid: int, request: Request):
    user = get_current_user(request)
    if not user or user["role"] not in ("admin", "engineer", "supervisor"):
        return JSONResponse({"ok": False, "error": "غير مصرح"}, status_code=403)
    if uid == user["id"]:
        return JSONResponse({"ok": False, "error": "لا يمكنك تعطيل حسابك بنفسك"})

    db = get_db()
    target = db.execute("SELECT role, active FROM users WHERE id = ?", (uid,)).fetchone()
    if not target:
        db.close()
        return JSONResponse({"ok": False, "error": "المستخدم غير موجود"}, status_code=404)
    if target["role"] == "admin" and target["active"] == 1:
        cnt_row = db.execute("SELECT COUNT(*) AS c FROM users WHERE role = 'admin' AND active = 1").fetchone()
        admin_cnt = cnt_row["c"] if USE_PG else cnt_row[0]
        if admin_cnt <= 1:
            db.close()
            return JSONResponse({"ok": False, "error": "يجب بقاء مدير نظام نشط واحد على الأقل"})

    db.execute("UPDATE users SET active = CASE WHEN active = 1 THEN 0 ELSE 1 END WHERE id = ?", (uid,))
    db.commit()
    db.close()
    return {"ok": True}


@app.get("/api/export/excel")
async def export_excel():
    db = get_db()
    rows = db.execute("SELECT * FROM requests ORDER BY id DESC").fetchall()
    db.close()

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
