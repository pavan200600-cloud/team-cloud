"""admin-fn: Hospital/health-centre Admin APIs.

Multi-hospital keyed by hospitalId:
- GET  /admin/doctors          - list hospitals & doctors (default + custom in SlotsTable)
- POST /admin/doctors          - add doctor & department for a hospital
- POST /admin/slots            - create slots for hospitalId + doctorId + date
- PUT  /admin/slots/block      - block a free slot or unblock a blocked slot
- GET  /admin/stats            - utilisation & no-show summary for hospitalId + date
"""
import json
import os
import re

import boto3
from botocore.exceptions import ClientError

dynamodb = boto3.resource("dynamodb")
SLOTS = dynamodb.Table(os.environ["SLOTS_TABLE"])
APPOINTMENTS = dynamodb.Table(os.environ["APPOINTMENTS_TABLE"])
QUEUE = dynamodb.Table(os.environ["QUEUE_TABLE"])

DEFAULT_HOSPITALS = [
    {"hospitalId": "H1", "name": "Chigateri District Hospital, Davanagere"},
    {"hospitalId": "H2", "name": "Bapuji Hospital, Davanagere"},
    {"hospitalId": "H3", "name": "SSIMS, Davanagere"},
    {"hospitalId": "H4", "name": "Arogya Central Hospital, Bengaluru"},
    {"hospitalId": "H5", "name": "Mysuru Heritage Health Hospital, Mysuru"},
]

DEFAULT_DOCTORS = [
    {"doctorId": "dr-ananya", "name": "Dr. Ananya (Demo)", "dept": "General Medicine", "avgMin": 10},
    {"doctorId": "dr-ravi", "name": "Dr. Ravi (Demo)", "dept": "Paediatrics", "avgMin": 10},
]

DEFAULT_SLOT_TIMES = [
    "11:00", "11:10", "11:20", "11:30", "11:40", "11:50",
    "12:00", "12:10", "12:20", "12:30", "12:40",
    "17:30", "17:40", "17:50", "18:00", "18:10", "18:20", "18:30", "18:40",
]

HEADERS = {
    "Content-Type": "application/json",
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET,POST,PUT",
    "Access-Control-Allow-Headers": "*",
}


def _resp(status, body):
    return {"statusCode": status, "headers": HEADERS, "body": json.dumps(body, default=str)}


def _body(event):
    try:
        return json.loads(event.get("body") or "{}")
    except json.JSONDecodeError:
        return {}


def _list_custom_doctors(hospital_id=None):
    out = SLOTS.query(
        KeyConditionExpression="PK = :pk",
        ExpressionAttributeValues={":pk": "META#DOCTORS"},
    )
    items = out.get("Items", [])
    if hospital_id:
        items = [i for i in items if i.get("hospitalId") == hospital_id]
    return [{
        "hospitalId": i.get("hospitalId"),
        "doctorId": i.get("doctorId"),
        "name": i.get("name"),
        "dept": i.get("dept", "General Medicine"),
        "avgMin": int(i.get("avgMin", 10)),
    } for i in items]


def _doctors_for_hospital(hospital_id):
    doctors = [dict(d, hospitalId=hospital_id) for d in DEFAULT_DOCTORS]
    seen = {d["doctorId"] for d in doctors}
    for custom in _list_custom_doctors(hospital_id):
        if custom["doctorId"] not in seen:
            doctors.append(custom)
            seen.add(custom["doctorId"])
    return doctors


def get_doctors(event):
    q = event.get("queryStringParameters") or {}
    hospital_id = q.get("hospitalId")
    if hospital_id:
        return _resp(200, {"hospitalId": hospital_id, "doctors": _doctors_for_hospital(hospital_id), "hospitals": DEFAULT_HOSPITALS})
    all_custom = _list_custom_doctors()
    by_hospital = {}
    for h in DEFAULT_HOSPITALS:
        hid = h["hospitalId"]
        docs = [dict(d, hospitalId=hid) for d in DEFAULT_DOCTORS]
        seen = {d["doctorId"] for d in docs}
        for c in all_custom:
            if c["hospitalId"] == hid and c["doctorId"] not in seen:
                docs.append(c)
                seen.add(c["doctorId"])
        by_hospital[hid] = docs
    return _resp(200, {"hospitals": DEFAULT_HOSPITALS, "doctors": DEFAULT_DOCTORS, "byHospital": by_hospital})


def add_doctor(event):
    data = _body(event)
    hospital_id = data.get("hospitalId")
    name = (data.get("name") or "").strip()
    dept = (data.get("dept") or "General Medicine").strip()
    raw_id = (data.get("doctorId") or name).strip().lower()
    doctor_id = re.sub(r"[^a-z0-9-]+", "-", raw_id).strip("-")
    if not hospital_id or not name or not doctor_id:
        return _resp(400, {"error": "hospitalId, name and valid doctorId are required"})
    SLOTS.put_item(Item={
        "PK": "META#DOCTORS",
        "SK": f"{hospital_id}#{doctor_id}",
        "hospitalId": hospital_id,
        "doctorId": doctor_id,
        "name": name,
        "dept": dept,
        "avgMin": 10,
    })
    return _resp(201, {"hospitalId": hospital_id, "doctorId": doctor_id, "name": name, "dept": dept, "avgMin": 10})


def create_slots(event):
    data = _body(event)
    hospital_id = data.get("hospitalId")
    doctor_id = data.get("doctorId")
    date = data.get("date")
    times = data.get("times") or DEFAULT_SLOT_TIMES
    if not all([hospital_id, doctor_id, date]):
        return _resp(400, {"error": "hospitalId, doctorId and date are required"})
    pk = f"{hospital_id}#{doctor_id}#{date}"
    created = 0
    skipped = 0
    for t in times:
        t = str(t).strip()
        if not t:
            continue
        try:
            SLOTS.put_item(
                Item={
                    "PK": pk, "SK": t,
                    "hospitalId": hospital_id, "doctorId": doctor_id,
                    "date": date, "time": t, "status": "free",
                },
                ConditionExpression="attribute_not_exists(PK)",
            )
            created += 1
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                skipped += 1
            else:
                return _resp(500, {"error": str(e)})
    return _resp(201, {"hospitalId": hospital_id, "doctorId": doctor_id, "date": date, "created": created, "skipped": skipped})


def block_slot(event):
    data = _body(event)
    hospital_id = data.get("hospitalId")
    doctor_id = data.get("doctorId")
    date = data.get("date")
    time = data.get("time")
    block = bool(data.get("block", True))
    if not all([hospital_id, doctor_id, date, time]):
        return _resp(400, {"error": "hospitalId, doctorId, date and time are required"})
    pk = f"{hospital_id}#{doctor_id}#{date}"
    target_status = "blocked" if block else "free"
    expected_status = "free" if block else "blocked"
    try:
        SLOTS.update_item(
            Key={"PK": pk, "SK": time},
            ConditionExpression="attribute_exists(PK) AND #s = :expected",
            UpdateExpression="SET #s = :target",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":expected": expected_status, ":target": target_status},
        )
    except ClientError as e:
        if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return _resp(409, {"error": f"Slot cannot be changed (must currently be {expected_status})."})
        return _resp(500, {"error": str(e)})
    return _resp(200, {"hospitalId": hospital_id, "doctorId": doctor_id, "date": date, "time": time, "status": target_status})


def get_stats(event):
    q = event.get("queryStringParameters") or {}
    hospital_id = q.get("hospitalId", "H1")
    date = q.get("date")
    if not date:
        return _resp(400, {"error": "date is required"})
    doctors = _doctors_for_hospital(hospital_id)

    total_slots = free_slots = booked_slots = blocked_slots = 0
    waiting_count = inconsult_count = completed_count = cancelled_count = noshow_count = 0
    doctor_breakdown = []

    for doc in doctors:
        did = doc["doctorId"]
        pk = f"{hospital_id}#{did}#{date}"
        s_items = SLOTS.query(KeyConditionExpression="PK = :pk", ExpressionAttributeValues={":pk": pk}).get("Items", [])
        q_items = QUEUE.query(KeyConditionExpression="PK = :pk", ExpressionAttributeValues={":pk": pk}).get("Items", [])

        d_free = sum(1 for i in s_items if i.get("status") == "free")
        d_booked = sum(1 for i in s_items if i.get("status") == "booked")
        d_blocked = sum(1 for i in s_items if i.get("status") == "blocked")
        d_total = len(s_items)

        d_wait = sum(1 for i in q_items if i.get("status") == "waiting")
        d_inconsult = sum(1 for i in q_items if i.get("status") == "in-consult")
        d_completed = sum(1 for i in q_items if i.get("status") == "completed")
        d_cancelled = sum(1 for i in q_items if i.get("status") == "cancelled")
        d_noshow = sum(1 for i in q_items if i.get("status") == "no-show")

        total_slots += d_total
        free_slots += d_free
        booked_slots += d_booked
        blocked_slots += d_blocked
        waiting_count += d_wait
        inconsult_count += d_inconsult
        completed_count += d_completed
        cancelled_count += d_cancelled
        noshow_count += d_noshow

        active_capacity = max(1, d_total - d_blocked)
        doctor_breakdown.append({
            "doctorId": did,
            "name": doc["name"],
            "dept": doc.get("dept", ""),
            "totalSlots": d_total,
            "freeSlots": d_free,
            "bookedSlots": d_booked,
            "blockedSlots": d_blocked,
            "waiting": d_wait,
            "inConsult": d_inconsult,
            "completed": d_completed,
            "cancelled": d_cancelled,
            "noShow": d_noshow,
            "utilisationPercent": round((d_booked / active_capacity) * 100) if d_total else 0,
        })

    active_total = max(1, total_slots - blocked_slots)
    utilisation = round((booked_slots / active_total) * 100) if total_slots else 0
    return _resp(200, {
        "hospitalId": hospital_id,
        "date": date,
        "summary": {
            "totalSlots": total_slots,
            "freeSlots": free_slots,
            "bookedSlots": booked_slots,
            "blockedSlots": blocked_slots,
            "utilisationPercent": utilisation,
            "waiting": waiting_count,
            "inConsult": inconsult_count,
            "completed": completed_count,
            "cancelled": cancelled_count,
            "noShow": noshow_count,
        },
        "doctors": doctor_breakdown,
    })


def lambda_handler(event, context):
    method = event.get("httpMethod") or event.get("requestContext", {}).get("http", {}).get("method", "")
    path = event.get("path") or event.get("requestContext", {}).get("http", {}).get("path", "")
    if method == "GET" and path == "/admin/doctors":
        return get_doctors(event)
    if method == "POST" and path == "/admin/doctors":
        return add_doctor(event)
    if method == "POST" and path == "/admin/slots":
        return create_slots(event)
    if method == "PUT" and path == "/admin/slots/block":
        return block_slot(event)
    if method == "GET" and path == "/admin/stats":
        return get_stats(event)
    return _resp(404, {"error": f"Route not found: {method} {path}"})
