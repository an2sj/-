import hashlib
import hmac
import io
import os
import secrets
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel

try:
    import psycopg
    from psycopg.rows import dict_row
except Exception:  # pragma: no cover
    psycopg = None
    dict_row = None

APP_DIR = Path(__file__).resolve().parent
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
USE_PG = bool(DATABASE_URL and psycopg is not None)
SQLITE_PATH = Path(os.getenv("SQLITE_PATH", str(APP_DIR / "mgms.db")))
SESSION_SECRET = os.getenv("SESSION_SECRET", "mgms-jhc-secret-change-me")
SESSION_COOKIE = "mgms_session"

SUPER_ADMIN_MOBILES = {
    "0509689622",  # أنس جبران ذياب
    "0538148424",  # م عبدالعزيز دغريري
    "0542529027",  # الحساب المضاف بصلاحية كاملة
}

DEFAULT_INVENTORY = [
    ("أكسجين طبي (O₂)", "كبيرة (J / 50L)", 25, 5),
    ("أكسجين طبي (O₂)", "متوسطة (E / 10L)", 30, 8),
    ("هواء طبي (Medical Air)", "كبيرة (J / 50L)", 12, 4),
    ("ثاني أكسيد الكربون (CO₂)", "متوسطة (E / 10L)", 10, 3),
    ("نيتروجين (N₂)", "متوسطة (E / 10L)", 8, 2),
    ("أكسيد النيتروز (N₂O)", "متوسطة (E / 10L)", 6, 2),
]

DEFAULT_USERS = [
    ("أنس جبران ذياب", "0509689622", "123456", "admin", "قسم الميكانيكا - الغازات الطبية", 1),
    ("م عبدالعزيز دغريري", "0538148424", "123456", "engineer", "قسم الميكانيكا - الغازات الطبية", 1),
    ("مدير الغازات الطبية", "0542529027", "123456", "admin", "قسم الميكانيكا - الغازات الطبية", 1),
    ("أمجد بعيطي", "0530719939", "123456", "technician", "قسم الميكانيكا - الغازات الطبية", 1),
    ("نجمي خان", "0566915584", "123456", "technician", "قسم الميكانيكا - الغازات الطبية", 1),
    ("راجي كومار", "0539801453", "123456", "technician", "قسم الميكانيكا - الغازات الطبية", 1),
]

app = FastAPI(title="MGMS API", version="2.4.0")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def hash_password(password: str) -> str:
    salt = secrets.token_hex(8)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100_000).hex()
    return f"{salt}${digest}"


def verify_password(password: str, stored: str) -> bool:
    if not stored or "$" not in stored:
        return password == stored
    salt, expected = stored.split("$", 1)
    actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100_000).hex()
    return hmac.compare_digest(actual, expected)


def sign_token(user_id: int) -> str:
    payload = f"{user_id}.{secrets.token_urlsafe(12)}"
    sig = hmac.new(SESSION_SECRET.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def verify_token(token: str | None) -> int | None:
    if not token or token.count(".") != 2:
        return None
    user_part, nonce, sig = token.split(".")
    payload = f"{user_part}.{nonce}"
    expected = hmac.new(SESSION_SECRET.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        return int(user_part)
    except ValueError:
        return None


class DBConn:
    def __init__(self, conn: Any, is_pg: bool):
        self.conn = conn
        self.is_pg = is_pg

    def _sql(self, query: str) -> str:
        return query.replace("?", "%s") if self.is_pg else query

    def execute(self, query: str, params: tuple | list = ()):
        sql = self._sql(query)
        if self.is_pg:
            cur = self.conn.cursor(row_factory=dict_row)
            cur.execute(sql, params)
            return cur
        cur = self.conn.cursor()
        cur.execute(sql, params)
        return cur

    def commit(self) -> None:
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()


def get_db() -> DBConn:
    if USE_PG:
        conn = psycopg.connect(DATABASE_URL, autocommit=False)
        return DBConn(conn, True)
    conn = sqlite3.connect(str(SQLITE_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return DBConn(conn, False)


def init_db() -> None:
    db = get_db()
    try:
        if USE_PG:
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id SERIAL PRIMARY KEY,
                    name TEXT NOT NULL,
                    mobile TEXT UNIQUE NOT NULL,
                    password_hash TEXT NOT NULL,
                    role TEXT NOT NULL DEFAULT 'technician',
                    department TEXT NOT NULL DEFAULT 'قسم الميكانيكا - الغازات الطبية',
                    active INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                )
                """
            )
            db.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS password_hash TEXT")
            db.execute(
                """
                DO $$
                BEGIN
                    IF EXISTS (
                        SELECT 1 FROM information_schema.columns
                        WHERE table_name = 'users' AND column_name = 'password'
                    ) THEN
                        UPDATE users SET password_hash = password WHERE password_hash IS NULL;
                    END IF;
                END $$;
                """
            )
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS inventory (
                    id SERIAL PRIMARY KEY,
                    gas_name TEXT NOT NULL,
                    cylinder_size TEXT NOT NULL,
                    full_count INTEGER NOT NULL DEFAULT 0,
                    empty_count INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL,
                    UNIQUE(gas_name, cylinder_size)
                )
                """
            )
            db.execute("ALTER TABLE inventory ADD COLUMN IF NOT EXISTS updated_at TEXT")
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS requests (
                    id SERIAL PRIMARY KEY,
                    request_code TEXT UNIQUE NOT NULL,
                    department TEXT NOT NULL,
                    location TEXT NOT NULL,
                    gas_name TEXT NOT NULL,
                    cylinder_size TEXT NOT NULL,
                    quantity INTEGER NOT NULL DEFAULT 1,
                    priority TEXT NOT NULL DEFAULT 'عادي',
                    requester_name TEXT NOT NULL,
                    requester_mobile TEXT NOT NULL,
                    notes TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'جديد',
                    assigned_tech_id INTEGER,
                    assigned_to TEXT,
                    idempotency_key TEXT UNIQUE,
                    stock_deducted INTEGER NOT NULL DEFAULT 0,
                    received_at TEXT,
                    completed_at TEXT,
                    created_at TEXT NOT NULL
                )
                """
            )
        else:
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    mobile TEXT UNIQUE NOT NULL,
                    password_hash TEXT NOT NULL,
                    role TEXT NOT NULL DEFAULT 'technician',
                    department TEXT NOT NULL DEFAULT 'قسم الميكانيكا - الغازات الطبية',
                    active INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                )
                """
            )
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS inventory (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    gas_name TEXT NOT NULL,
                    cylinder_size TEXT NOT NULL,
                    full_count INTEGER NOT NULL DEFAULT 0,
                    empty_count INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL,
                    UNIQUE(gas_name, cylinder_size)
                )
                """
            )
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS requests (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    request_code TEXT UNIQUE NOT NULL,
                    department TEXT NOT NULL,
                    location TEXT NOT NULL,
                    gas_name TEXT NOT NULL,
                    cylinder_size TEXT NOT NULL,
                    quantity INTEGER NOT NULL DEFAULT 1,
                    priority TEXT NOT NULL DEFAULT 'عادي',
                    requester_name TEXT NOT NULL,
                    requester_mobile TEXT NOT NULL,
                    notes TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'جديد',
                    assigned_tech_id INTEGER,
                    assigned_to TEXT,
                    idempotency_key TEXT UNIQUE,
                    stock_deducted INTEGER NOT NULL DEFAULT 0,
                    received_at TEXT,
                    completed_at TEXT,
                    created_at TEXT NOT NULL
                )
                """
            )

        for name, mobile, raw_pass, role, dept, active in DEFAULT_USERS:
            row = db.execute("SELECT id FROM users WHERE mobile = ?", (mobile,)).fetchone()
            if not row:
                db.execute(
                    """
                    INSERT INTO users (name, mobile, password_hash, role, department, active, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (name, mobile, hash_password(raw_pass), role, dept, active, now_iso()),
                )

        for gas_name, cyl_size, full_cnt, empty_cnt in DEFAULT_INVENTORY:
            row = db.execute(
                "SELECT id FROM inventory WHERE gas_name = ? AND cylinder_size = ?",
                (gas_name, cyl_size),
            ).fetchone()
            if not row:
                db.execute(
                    """
                    INSERT INTO inventory (gas_name, cylinder_size, full_count, empty_count, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (gas_name, cyl_size, full_cnt, empty_cnt, now_iso()),
                )

        db.commit()
    finally:
        db.close()


@app.on_event("startup")
def on_startup() -> None:
    init_db()


def serialize_user(row: Any) -> dict[str, Any]:
    d = dict(row)
    d.pop("password_hash", None)
    d.pop("password", None)
    d["active"] = bool(d.get("active", 1))
    return d


def get_current_user(request: Request, db: DBConn) -> dict[str, Any] | None:
    token = request.cookies.get(SESSION_COOKIE)
    uid = verify_token(token)
    if not uid:
        return None
    row = db.execute("SELECT * FROM users WHERE id = ? AND active = 1", (uid,)).fetchone()
    return serialize_user(row) if row else None


def is_super_admin(user: dict[str, Any] | None) -> bool:
    if not user:
        return False
    mobile = str(user.get("mobile") or "").strip()
    role = str(user.get("role") or "").strip()
    return mobile in SUPER_ADMIN_MOBILES and role in {"admin", "engineer"}


def require_super_admin(user: dict[str, Any] | None) -> None:
    if not user:
        raise HTTPException(status_code=401, detail="يجب تسجيل الدخول")
    if not is_super_admin(user):
        raise HTTPException(status_code=403, detail="الصلاحية محصورة في الإدارة العليا فقط")


def _pdf_escape(text: str) -> str:
    return (
        str(text or "")
        .replace("\\", "\\\\")
        .replace("(", "\\(")
        .replace(")", "\\)")
    )


def build_work_order_pdf(req: dict[str, Any]) -> bytes:
    """توليد ملف PDF لأمر العمل المكتمل بدون مكتبات خارجية."""
    lines = [
        "Jazan Health Cluster - Prince Mohammed bin Nasser Hospital",
        "MGMS - Medical Gas Work Order (Completed)",
        "------------------------------------------------------------",
        f"Work Order Code : {req.get('request_code', '')}",
        f"Status          : {req.get('status', '')}",
        f"Priority        : {req.get('priority', '')}",
        f"Department      : {req.get('department', '')}",
        f"Location / Room : {req.get('location', '')}",
        f"Gas Type        : {req.get('gas_name', '')}",
        f"Cylinder Size   : {req.get('cylinder_size', '')}",
        f"Quantity        : {req.get('quantity', 1)}",
        f"Requester Name  : {req.get('requester_name', '')}",
        f"Requester Phone : {req.get('requester_mobile', '')}",
        f"Assigned Tech   : {req.get('assigned_to') or 'Unassigned'}",
        f"Notes           : {req.get('notes') or '-'}",
        f"Created At      : {req.get('created_at') or '-'}",
        f"Received At     : {req.get('received_at') or '-'}",
        f"Completed At    : {req.get('completed_at') or '-'}",
        "------------------------------------------------------------",
        "Authorized by MGMS Super Admins (0509689622 / 0538148424 / 0542529027)",
    ]

    content_parts = ["BT", "/F1 11 Tf", "50 760 Td", "18 TL"]
    for idx, line in enumerate(lines):
        if idx == 0:
            content_parts.append("/F1 14 Tf")
            content_parts.append(f"({_pdf_escape(line)}) Tj")
            content_parts.append("/F1 11 Tf")
        else:
            content_parts.append(f"T* ({_pdf_escape(line)}) Tj")
    content_parts.append("ET")
    stream_bytes = "\n".join(content_parts).encode("latin-1", errors="replace")

    objects: list[bytes] = []
    objects.append(b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n")
    objects.append(b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n")
    objects.append(
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >> endobj\n"
    )
    objects.append(b"4 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n")
    objects.append(
        f"5 0 obj << /Length {len(stream_bytes)} >> stream\n".encode("ascii")
        + stream_bytes
        + b"\nendstream endobj\n"
    )

    pdf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objects:
        offsets.append(len(pdf))
        pdf.extend(obj)

    xref_pos = len(pdf)
    pdf.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    pdf.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        pdf.extend(f"{off:010d} 00000 n \n".encode("ascii"))

    pdf.extend(
        f"trailer << /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    return bytes(pdf)


class LoginPayload(BaseModel):
    mobile: str
    password: str


class RegisterPayload(BaseModel):
    name: str
    mobile: str
    department: str = "قسم الميكانيكا - الغازات الطبية"
    password: str = "123456"


class RequestCreatePayload(BaseModel):
    department: str
    location: str
    gas_name: str = "أكسجين طبي (O₂)"
    cylinder_size: str = "متوسطة (E / 10L)"
    quantity: int = 1
    priority: str = "عادي"
    requester_name: str
    requester_mobile: str
    notes: str = ""
    idempotency_key: str | None = None


class AssignPayload(BaseModel):
    tech_id: int


class StatusPayload(BaseModel):
    action: str  # accept | complete | cancel


class InventoryCreatePayload(BaseModel):
    gas_name: str
    cylinder_size: str
    full_count: int = 0
    empty_count: int = 0


class InventoryUpdatePayload(BaseModel):
    full_count: int
    empty_count: int


class UserCreatePayload(BaseModel):
    name: str
    mobile: str
    password: str = "123456"
    role: str = "technician"
    department: str = "قسم الميكانيكا - الغازات الطبية"
    active: bool = True


class UserUpdatePayload(BaseModel):
    role: str
    active: bool = True


def find_template_file(filename: str) -> Path | None:
    for candidate in (APP_DIR / filename, APP_DIR / "templates" / filename, APP_DIR / "static" / filename):
        if candidate.exists() and candidate.is_file():
            return candidate
    return None


@app.get("/", response_class=HTMLResponse)
@app.get("/report", response_class=HTMLResponse)
@app.get("/order", response_class=HTMLResponse)
def serve_index():
    html_file = find_template_file("index.html")
    if html_file:
        return HTMLResponse(html_file.read_text(encoding="utf-8"))
    return HTMLResponse("<h1>MGMS Server Running</h1>", status_code=200)


@app.get("/jazan_health_logo.jpg")
def serve_logo():
    logo = find_template_file("jazan_health_logo.jpg")
    if logo:
        return FileResponse(str(logo))
    return JSONResponse({"ok": False, "error": "Logo not found"}, status_code=404)


@app.get("/api/me")
def api_me(request: Request):
    db = get_db()
    try:
        user = get_current_user(request, db)
        return {"ok": True, "user": user}
    finally:
        db.close()


@app.post("/api/login")
def api_login(payload: LoginPayload):
    mobile = payload.mobile.strip()
    db = get_db()
    try:
        row = db.execute("SELECT * FROM users WHERE mobile = ?", (mobile,)).fetchone()
        if not row:
            return {"ok": False, "error": "رقم الجوال أو كلمة المرور غير صحيحة"}
        row_dict = dict(row)
        stored_pass = row_dict.get("password_hash") or row_dict.get("password") or ""
        if not verify_password(payload.password, stored_pass):
            return {"ok": False, "error": "رقم الجوال أو كلمة المرور غير صحيحة"}
        if not row_dict.get("active", 1):
            return {"ok": False, "error": "الحساب غير مفعل بعد"}

        user = serialize_user(row_dict)
        resp = JSONResponse({"ok": True, "user": user})
        resp.set_cookie(
            key=SESSION_COOKIE,
            value=sign_token(int(row_dict["id"])),
            httponly=True,
            samesite="lax",
            max_age=60 * 60 * 24 * 14,
        )
        return resp
    finally:
        db.close()


@app.post("/api/logout")
def api_logout():
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(SESSION_COOKIE)
    return resp


@app.post("/api/register")
def api_register(payload: RegisterPayload):
    mobile = payload.mobile.strip()
    name = payload.name.strip()
    if not name or not mobile:
        return {"ok": False, "error": "الاسم ورقم الجوال مطلوبان"}
    db = get_db()
    try:
        existing = db.execute("SELECT id FROM users WHERE mobile = ?", (mobile,)).fetchone()
        if existing:
            return {"ok": False, "error": "رقم الجوال مسجل مسبقاً"}
        db.execute(
            """
            INSERT INTO users (name, mobile, password_hash, role, department, active, created_at)
            VALUES (?, ?, ?, 'technician', ?, 0, ?)
            """,
            (name, mobile, hash_password(payload.password or "123456"), payload.department.strip() or "قسم الميكانيكا - الغازات الطبية", now_iso()),
        )
        db.commit()
        return {"ok": True, "message": "تم إرسال طلب التسجيل، بانتظار تفعيل الإدارة العليا."}
    finally:
        db.close()


@app.post("/api/requests")
def api_create_request(payload: RequestCreatePayload, x_idempotency_key: str | None = Header(default=None)):
    key = (x_idempotency_key or payload.idempotency_key or "").strip() or None
    qty = max(1, int(payload.quantity or 1))
    db = get_db()
    try:
        if key:
            dup = db.execute("SELECT * FROM requests WHERE idempotency_key = ?", (key,)).fetchone()
            if dup:
                return {"ok": True, "request_code": dup["request_code"], "request": dict(dup), "deduplicated": True}

        stamp = datetime.now(timezone.utc).strftime("%y%m%d%H%M%S")
        code = f"JHC-{stamp}-{secrets.randbelow(90) + 10}"
        created = now_iso()
        db.execute(
            """
            INSERT INTO requests (
                request_code, department, location, gas_name, cylinder_size,
                quantity, priority, requester_name, requester_mobile, notes,
                status, idempotency_key, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'جديد', ?, ?)
            """,
            (
                code,
                payload.department.strip(),
                payload.location.strip(),
                payload.gas_name.strip(),
                payload.cylinder_size.strip(),
                qty,
                payload.priority.strip() or "عادي",
                payload.requester_name.strip(),
                payload.requester_mobile.strip(),
                payload.notes.strip(),
                key,
                created,
            ),
        )
        db.commit()
        row = db.execute("SELECT * FROM requests WHERE request_code = ?", (code,)).fetchone()
        return {"ok": True, "request_code": code, "request": dict(row) if row else None}
    finally:
        db.close()


@app.get("/api/requests")
def api_list_requests(request: Request, status: str = "", mobile: str = ""):
    db = get_db()
    try:
        user = get_current_user(request, db)
        sql = "SELECT * FROM requests WHERE 1=1"
        params: list[Any] = []

        if user and user["role"] == "technician" and not is_super_admin(user):
            sql += " AND (assigned_tech_id = ? OR status = 'جديد')"
            params.append(user["id"])

        if status:
            sql += " AND status = ?"
            params.append(status)
        if mobile:
            sql += " AND requester_mobile = ?"
            params.append(mobile.strip())

        sql += " ORDER BY id DESC"
        rows = db.execute(sql, params).fetchall()
        return {"ok": True, "requests": [dict(r) for r in rows]}
    finally:
        db.close()


@app.get("/api/requests/{req_id}/work-order.pdf")
def api_request_work_order_pdf(req_id: int, request: Request):
    db = get_db()
    try:
        user = get_current_user(request, db)
        if not user:
            raise HTTPException(status_code=401, detail="يجب تسجيل الدخول")

        row = db.execute("SELECT * FROM requests WHERE id = ?", (req_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="البلاغ غير موجود")

        req = dict(row)
        super_admin = is_super_admin(user)
        if not super_admin and req.get("assigned_tech_id") != user["id"]:
            raise HTTPException(status_code=403, detail="غير مصرح لك بتحميل أمر العمل")

        if req.get("status") != "مكتمل":
            raise HTTPException(status_code=400, detail="أمر العمل PDF متاح بعد إتمام البلاغ فقط")

        pdf_bytes = build_work_order_pdf(req)
        filename = f"work-order-{req.get('request_code', req_id)}.pdf"
        return StreamingResponse(
            io.BytesIO(pdf_bytes),
            media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )
    finally:
        db.close()


@app.delete("/api/requests/{req_id}")
def api_delete_request(req_id: int, request: Request):
    db = get_db()
    try:
        user = get_current_user(request, db)
        require_super_admin(user)

        row = db.execute("SELECT id FROM requests WHERE id = ?", (req_id,)).fetchone()
        if not row:
            return {"ok": False, "error": "البلاغ غير موجود"}

        db.execute("DELETE FROM requests WHERE id = ?", (req_id,))
        db.commit()
        return {"ok": True}
    finally:
        db.close()


@app.get("/api/technicians")
def api_technicians(request: Request):
    db = get_db()
    try:
        user = get_current_user(request, db)
        require_super_admin(user)
        techs = db.execute(
            "SELECT id, name, mobile, role, department, active FROM users WHERE role = 'technician' AND active = 1 ORDER BY id ASC"
        ).fetchall()
        result = []
        for t in techs:
            cnt_row = db.execute(
                "SELECT COUNT(*) AS cnt FROM requests WHERE assigned_tech_id = ? AND status IN ('موجّه', 'قيد التنفيذ')",
                (t["id"],),
            ).fetchone()
            active_load = int(cnt_row["cnt"] or 0)
            result.append({
                "id": t["id"],
                "name": t["name"],
                "mobile": t["mobile"],
                "department": t["department"],
                "active_load": active_load,
                "availability": "متاح" if active_load < 2 else "مشغول",
            })
        return {"ok": True, "technicians": result}
    finally:
        db.close()


@app.post("/api/requests/{req_id}/assign")
def api_assign_request(req_id: int, payload: AssignPayload, request: Request):
    db = get_db()
    try:
        user = get_current_user(request, db)
        require_super_admin(user)
        tech = db.execute("SELECT id, name FROM users WHERE id = ? AND active = 1", (payload.tech_id,)).fetchone()
        if not tech:
            return {"ok": False, "error": "الفني غير موجود"}
        req = db.execute("SELECT * FROM requests WHERE id = ?", (req_id,)).fetchone()
        if not req:
            return {"ok": False, "error": "البلاغ غير موجود"}
        db.execute(
            "UPDATE requests SET assigned_tech_id = ?, assigned_to = ?, status = 'موجّه' WHERE id = ?",
            (tech["id"], tech["name"], req_id),
        )
        db.commit()
        return {"ok": True}
    finally:
        db.close()


@app.post("/api/requests/{req_id}/status")
def api_update_request_status(req_id: int, payload: StatusPayload, request: Request):
    db = get_db()
    try:
        user = get_current_user(request, db)
        if not user:
            return {"ok": False, "error": "يجب تسجيل الدخول"}

        req = db.execute("SELECT * FROM requests WHERE id = ?", (req_id,)).fetchone()
        if not req:
            return {"ok": False, "error": "البلاغ غير موجود"}

        super_admin = is_super_admin(user)
        if not super_admin and req["assigned_tech_id"] != user["id"]:
            return {"ok": False, "error": "هذا البلاغ غير مسند إليك"}

        action = payload.action
        if action == "accept":
            if req["status"] not in ("جديد", "موجّه"):
                return {"ok": False, "error": "لا يمكن استلام هذا البلاغ في حالته الحالية"}
            db.execute(
                "UPDATE requests SET status = 'قيد التنفيذ', received_at = ? WHERE id = ?",
                (now_iso(), req_id),
            )
        elif action == "complete":
            if req["status"] != "قيد التنفيذ":
                return {"ok": False, "error": "يجب استلام البلاغ أولاً قبل إتمامه"}
            if not req["stock_deducted"]:
                inv = db.execute(
                    "SELECT * FROM inventory WHERE gas_name = ? AND cylinder_size = ?",
                    (req["gas_name"], req["cylinder_size"]),
                ).fetchone()
                if inv:
                    qty = int(req["quantity"] or 1)
                    next_full = max(0, int(inv["full_count"]) - qty)
                    next_empty = int(inv["empty_count"]) + qty
                    db.execute(
                        "UPDATE inventory SET full_count = ?, empty_count = ?, updated_at = ? WHERE id = ?",
                        (next_full, next_empty, now_iso(), inv["id"]),
                    )
            db.execute(
                "UPDATE requests SET status = 'مكتمل', stock_deducted = 1, completed_at = ? WHERE id = ?",
                (now_iso(), req_id),
            )
        elif action == "cancel":
            if not super_admin:
                return {"ok": False, "error": "إلغاء البلاغات محصور في الإدارة العليا"}
            db.execute("UPDATE requests SET status = 'ملغى' WHERE id = ?", (req_id,))
        else:
            return {"ok": False, "error": "إجراء غير صالح"}

        db.commit()
        return {"ok": True}
    finally:
        db.close()


@app.get("/api/inventory")
def api_get_inventory(request: Request):
    db = get_db()
    try:
        user = get_current_user(request, db)
        require_super_admin(user)
        rows = db.execute("SELECT * FROM inventory ORDER BY id ASC").fetchall()
        return {"ok": True, "inventory": [dict(r) for r in rows]}
    finally:
        db.close()


@app.post("/api/inventory")
def api_create_inventory(payload: InventoryCreatePayload, request: Request):
    db = get_db()
    try:
        user = get_current_user(request, db)
        require_super_admin(user)
        gas = payload.gas_name.strip()
        size = payload.cylinder_size.strip()
        full_cnt = max(0, int(payload.full_count or 0))
        empty_cnt = max(0, int(payload.empty_count or 0))
        existing = db.execute(
            "SELECT * FROM inventory WHERE gas_name = ? AND cylinder_size = ?",
            (gas, size),
        ).fetchone()
        if existing:
            db.execute(
                "UPDATE inventory SET full_count = full_count + ?, empty_count = empty_count + ?, updated_at = ? WHERE id = ?",
                (full_cnt, empty_cnt, now_iso(), existing["id"]),
            )
        else:
            db.execute(
                "INSERT INTO inventory (gas_name, cylinder_size, full_count, empty_count, updated_at) VALUES (?, ?, ?, ?, ?)",
                (gas, size, full_cnt, empty_cnt, now_iso()),
            )
        db.commit()
        return {"ok": True}
    finally:
        db.close()


@app.patch("/api/inventory/{item_id}")
def api_update_inventory(item_id: int, payload: InventoryUpdatePayload, request: Request):
    db = get_db()
    try:
        user = get_current_user(request, db)
        require_super_admin(user)
        row = db.execute("SELECT id FROM inventory WHERE id = ?", (item_id,)).fetchone()
        if not row:
            return {"ok": False, "error": "الصنف غير موجود"}
        db.execute(
            "UPDATE inventory SET full_count = ?, empty_count = ?, updated_at = ? WHERE id = ?",
            (max(0, int(payload.full_count)), max(0, int(payload.empty_count)), now_iso(), item_id),
        )
        db.commit()
        return {"ok": True}
    finally:
        db.close()


@app.get("/api/users")
def api_list_users(request: Request):
    db = get_db()
    try:
        user = get_current_user(request, db)
        require_super_admin(user)
        rows = db.execute("SELECT id, name, mobile, role, department, active, created_at FROM users ORDER BY id ASC").fetchall()
        return {"ok": True, "users": [serialize_user(r) for r in rows]}
    finally:
        db.close()


@app.post("/api/users/create")
def api_create_user(payload: UserCreatePayload, request: Request):
    db = get_db()
    try:
        user = get_current_user(request, db)
        require_super_admin(user)
        mobile = payload.mobile.strip()
        if db.execute("SELECT id FROM users WHERE mobile = ?", (mobile,)).fetchone():
            return {"ok": False, "error": "رقم الجوال مسجل مسبقاً"}
        role = payload.role if payload.role in {"admin", "engineer", "supervisor", "technician", "nurse"} else "technician"
        db.execute(
            """
            INSERT INTO users (name, mobile, password_hash, role, department, active, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                payload.name.strip(),
                mobile,
                hash_password(payload.password.strip() or "123456"),
                role,
                payload.department.strip() or "قسم الميكانيكا - الغازات الطبية",
                1 if payload.active else 0,
                now_iso(),
            ),
        )
        db.commit()
        return {"ok": True}
    finally:
        db.close()


@app.post("/api/users/{uid}/update")
def api_update_user(uid: int, payload: UserUpdatePayload, request: Request):
    db = get_db()
    try:
        user = get_current_user(request, db)
        require_super_admin(user)
        target = db.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
        if not target:
            return {"ok": False, "error": "المستخدم غير موجود"}
        target_mobile = str(target["mobile"] or "").strip()
        if target_mobile in SUPER_ADMIN_MOBILES and payload.role not in {"admin", "engineer"}:
            return {"ok": False, "error": "لا يمكن خفض صلاحية حسابات الإدارة العليا"}
        role = payload.role if payload.role in {"admin", "engineer", "supervisor", "technician", "nurse"} else target["role"]
        active_val = 1 if (target_mobile in SUPER_ADMIN_MOBILES or payload.active) else 0
        db.execute("UPDATE users SET role = ?, active = ? WHERE id = ?", (role, active_val, uid))
        db.commit()
        return {"ok": True}
    finally:
        db.close()


@app.post("/api/users/{uid}/toggle")
def api_toggle_user(uid: int, request: Request):
    db = get_db()
    try:
        user = get_current_user(request, db)
        require_super_admin(user)
        target = db.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
        if not target:
            return {"ok": False, "error": "المستخدم غير موجود"}
        if str(target["mobile"] or "").strip() in SUPER_ADMIN_MOBILES or int(target["id"]) == int(user["id"]):
            return {"ok": False, "error": "هذا الحساب مقفل ولا يمكن تعطيله"}
        next_active = 0 if target["active"] else 1
        db.execute("UPDATE users SET active = ? WHERE id = ?", (next_active, uid))
        db.commit()
        return {"ok": True, "active": bool(next_active)}
    finally:
        db.close()


@app.get("/api/export/excel")
def api_export_csv(request: Request):
    db = get_db()
    try:
        user = get_current_user(request, db)
        require_super_admin(user)
        rows = db.execute("SELECT * FROM requests ORDER BY id DESC").fetchall()
        buf = io.StringIO()
        buf.write("\ufeffrequest_code,department,location,gas_name,cylinder_size,quantity,priority,status,assigned_to,requester_name,requester_mobile,created_at\n")
        for r in rows:
            vals = [
                r["request_code"], r["department"], r["location"], r["gas_name"],
                r["cylinder_size"], r["quantity"], r["priority"], r["status"],
                r["assigned_to"] or "", r["requester_name"], r["requester_mobile"], r["created_at"],
            ]
            buf.write(",".join(f'"{str(v).replace(chr(34), chr(34)*2)}"' for v in vals) + "\n")
        return StreamingResponse(
            io.BytesIO(buf.getvalue().encode("utf-8")),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="mgms_requests.csv"'},
        )
    finally:
        db.close()
