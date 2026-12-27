import os
from datetime import datetime
import httpx
from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

router = APIRouter(prefix="/api")

SUPER_ADMIN_MOBILES = {
    "0509689622",  # أنس جبران ذياب
    "0538148424",  # م عبدالعزيز دغريري
    "0542529027",  # الحساب المضاف بصلاحية كاملة
}

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()


class InventoryCreate(BaseModel):
    gas_name: str
    cylinder_size: str
    full_count: int = 0
    empty_count: int = 0


class InventoryUpdate(BaseModel):
    full_count: int
    empty_count: int


class UserRoleUpdate(BaseModel):
    role: str
    active: bool = True


def require_super_admin(current_user):
    mobile = (getattr(current_user, "mobile", "") or "").strip()
    role = (getattr(current_user, "role", "") or "").strip()
    if mobile not in SUPER_ADMIN_MOBILES or role not in {"admin", "engineer"}:
        raise HTTPException(status_code=403, detail="الصلاحية محصورة في الإدارة العليا فقط")


def notify_telegram_chat(chat_id: str | None, text: str):
    if not TELEGRAM_BOT_TOKEN or not chat_id:
        return
    try:
        httpx.post(
            f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage",
            json={"chat_id": chat_id, "text": text},
            timeout=5.0,
        )
    except Exception:
        pass


@router.post("/inventory")
def create_inventory(payload: InventoryCreate, db: Session, current_user):
    require_super_admin(current_user)
    # اربطها بنموذج Inventory في مشروعك واحفظ في PostgreSQL
    return {
        "ok": True,
        "item": {
            "gas_name": payload.gas_name,
            "cylinder_size": payload.cylinder_size,
            "full_count": max(0, payload.full_count),
            "empty_count": max(0, payload.empty_count),
        },
    }


@router.patch("/inventory/{item_id}")
def update_inventory(item_id: int, payload: InventoryUpdate, db: Session, current_user):
    require_super_admin(current_user)
    # حدّث full_count و empty_count للسجل item_id داخل PostgreSQL
    return {
        "ok": True,
        "id": item_id,
        "full_count": max(0, payload.full_count),
        "empty_count": max(0, payload.empty_count),
    }


@router.post("/users/{user_id}/update")
def update_user_role(user_id: int, payload: UserRoleUpdate, target_user, current_user):
    require_super_admin(current_user)
    target_mobile = (getattr(target_user, "mobile", "") or "").strip()
    if target_mobile in SUPER_ADMIN_MOBILES and payload.role not in {"admin", "engineer"}:
        raise HTTPException(status_code=403, detail="لا يمكن خفض صلاحية حسابات الإدارة العليا")
    return {"ok": True, "id": user_id, "role": payload.role, "active": payload.active}


@router.post("/requests")
def create_request_guarded(
    payload: dict,
    x_idempotency_key: str | None = Header(default=None),
    existing_request=None,
):
    key = x_idempotency_key or payload.get("idempotency_key")
    if existing_request:
        return {"ok": True, "request_code": existing_request.request_code, "deduplicated": True}

    msg = (
        f"🚨 بلاغ غازات جديد\n"
        f"القسم: {payload.get('department')} — {payload.get('location')}\n"
        f"النوع: {payload.get('gas_name')} × {payload.get('quantity')}\n"
        f"الأولوية: {payload.get('priority')}\n"
        f"المفتاح: {key or 'N/A'}"
    )
    notify_telegram_chat(os.getenv("DEFAULT_TECH_CHAT_ID"), msg)
    return {"ok": True, "request_code": f"JHC-{datetime.utcnow().strftime('%y%m%d%H%M')}"}
