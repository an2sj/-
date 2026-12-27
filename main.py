def build_work_order_html(req: dict[str, Any]) -> str:
    code = str(req.get("request_code") or "")
    dept = str(req.get("department") or "")
    loc = str(req.get("location") or "")
    gas = str(req.get("gas_name") or "")
    size = str(req.get("cylinder_size") or "")
    qty = str(req.get("quantity") or 1)
    priority = str(req.get("priority") or "")
    requester = str(req.get("requester_name") or "")
    mobile = str(req.get("requester_mobile") or "")
    assigned = str(req.get("assigned_to") or "")
    notes = str(req.get("notes") or "")
    created_at = str(req.get("created_at") or "")[:10]
    completed_at = str(req.get("completed_at") or "")[:10]
    status = str(req.get("status") or "")

    trades = [
        ("تكييف", "AC", False),
        ("كهرباء", "Electrical", False),
        ("نجارة", "Carpenter", False),
        ("سباكة", "Plumber", False),
        ("هاتف", "Telephone", False),
        ("ميكانيكا", "Mechanic", False),
        ("أحبار", "Ink", False),
        ("إلكترونيات", "Electronic", False),
        ("بناء", "Mason", False),
        ("دهان", "Painter", False),
        ("غازات طبية", "M. Gas", True),
    ]
    trade_headers = "".join(f"<th>{ar}<br><span class='en'>{en}</span></th>" for ar, en, _ in trades)
    trade_checks = "".join(f"<td class='center chk'>{'☑' if checked else '☐'}</td>" for _, _, checked in trades)

    is_done = status == "مكتمل"
    desc_text = f"{gas} ({size}) — {notes}".strip(" —")

    return f"""<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
<meta charset="UTF-8" />
<title>أمر عمل - {code}</title>
<style>
  @page {{ size: A4 portrait; margin: 10mm; }}
  body {{ font-family: Tahoma, Arial, sans-serif; margin: 0; padding: 12px; color: #111; background: #fff; }}
  .sheet {{ border: 2px solid #1f2937; padding: 10px; max-width: 820px; margin: auto; }}
  .top {{ display: flex; justify-content: space-between; align-items: center; gap: 12px; border-bottom: 2px solid #1f2937; padding-bottom: 8px; margin-bottom: 8px; }}
  .brand-wrap {{ display: flex; align-items: center; gap: 10px; }}
  .logo {{ width: 58px; height: 58px; object-fit: contain; border-radius: 8px; border: 1px solid #d1d5db; padding: 2px; background: #fff; }}
  .brand {{ font-weight: 700; font-size: 16px; color: #0f5c4d; }}
  .title {{ text-align: center; font-weight: 700; font-size: 17px; }}
  .meta {{ font-size: 12px; text-align: left; line-height: 1.7; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 12px; margin-bottom: 8px; }}
  th, td {{ border: 1px solid #374151; padding: 6px; vertical-align: middle; }}
  th {{ background: #f3f4f6; font-weight: 700; }}
  .en {{ font-size: 10px; color: #4b5563; font-weight: 400; }}
  .center {{ text-align: center; }}
  .chk {{ font-size: 16px; }}
  .grid-2 {{ display: grid; grid-template-columns: 1fr 1fr; gap: 8px; margin-bottom: 8px; }}
  .box {{ border: 1px solid #374151; padding: 8px; min-height: 90px; font-size: 12px; }}
  .box-title {{ font-weight: 700; border-bottom: 1px solid #d1d5db; padding-bottom: 4px; margin-bottom: 6px; }}
  .sign-grid {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; font-size: 12px; margin-top: 8px; }}
  .sign-box {{ border: 1px solid #374151; padding: 8px; min-height: 68px; }}
  .footer-lines {{ font-size: 12px; line-height: 2.1; margin-top: 8px; }}
  @media print {{ .no-print {{ display: none; }} body {{ padding: 0; }} }}
</style>
</head>
<body>
<div class="no-print" style="text-align:center;margin-bottom:10px;">
  <button onclick="window.print()" style="padding:8px 18px;font-size:14px;font-weight:700;cursor:pointer;">طباعة / حفظ PDF</button>
</div>
<div class="sheet">
  <div class="top">
    <div class="brand-wrap">
      <img src="/jazan_health_logo.jpg" alt="شعار تجمع جازان الصحي" class="logo" onerror="this.style.display='none'" />
      <div>
        <div class="brand">سراكو — SRACO</div>
        <div style="font-size:12px;">نموذج أمر عمل <span class="en">Job Order Form</span></div>
      </div>
    </div>
    <div class="title">مستشفى الأمير محمد بن ناصر<br><span class="en">Jazan Health Cluster</span></div>
    <div class="meta">
      <div><strong>رقم الأمر:</strong> {code}</div>
      <div><strong>التاريخ:</strong> {created_at}</div>
      <div><strong>الأولوية:</strong> {priority}</div>
    </div>
  </div>

  <table>
    <tr>
      <th>المستشفى / Hospital</th><td>تجمع جازان الصحي</td>
      <th>المبنى / Building</th><td>الخدمات / الطبية</td>
      <th>الدور / Floor</th><td>-</td>
    </tr>
    <tr>
      <th>القسم / Department</th><td>{dept}</td>
      <th>رقم الغرفة / Room</th><td>{loc}</td>
      <th>المشرف / Supervisor</th><td>{assigned}</td>
    </tr>
    <tr>
      <th>اسم طالب الصيانة</th><td>{requester}</td>
      <th>رقم التحويلة / Ext.</th><td>{mobile}</td>
      <th>الحالة / Status</th><td>{status}</td>
    </tr>
  </table>

  <table>
    <tr>{trade_headers}</tr>
    <tr>{trade_checks}</tr>
  </table>

  <div class="grid-2">
    <div class="box">
      <div class="box-title">وصف العمل / Job Description</div>
      <div>{desc_text}</div>
    </div>
    <div class="box">
      <div class="box-title">المواد المستخدمة / Material Used</div>
      <div>{gas} — {size} | الكمية: {qty}</div>
    </div>
  </div>

  <table>
    <tr>
      <td class="center">☐ في الانتظار / WAITING</td>
      <td class="center">☐ معلق / PENDING</td>
      <td class="center">{'☑' if is_done else '☐'} تم الإصلاح / COMPLETED</td>
    </tr>
  </table>

  <div class="sign-grid">
    <div class="sign-box"><strong>مدير المشروع / Project Manager:</strong><br>أنس جبران</div>
    <div class="sign-box"><strong>الفني / Technician:</strong><br>{assigned or '—'}</div>
    <div class="sign-box"><strong>مهندس المقاول / Contractor Eng.:</strong><br>—</div>
  </div>

  <div class="footer-lines">
    <div>تاريخ نهاية أمر العمل: {completed_at or '____/____/2026'} &nbsp;&nbsp;&nbsp; مدة تنفيذ العمل: ____________</div>
    <div>توقيع صاحب الطلب بانتهاء العمل: _______________________</div>
    <div>اعتماد مشرف الصيانة من قبل الوزارة: _______________________</div>
  </div>
</div>
</body>
</html>"""
