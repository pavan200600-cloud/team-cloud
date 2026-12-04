"""scheduling-fn: book / cancel / reschedule appointments.

Core rule: one slot = one DynamoDB item. A booking succeeds only if
the slot is still free, enforced by a conditional write / transaction.
That is how double booking is stopped, even if two people click at
the same second.

Waiting time formula (used everywhere in this project):
    waiting_time_minutes = patients_ahead * 10
    10 = doctor average consultation time in minutes.
    Recalculated on Next, cancel and reschedule.
"""
import base64
import datetime
import json
import os
import re
import uuid
from decimal import Decimal

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

dynamodb = boto3.resource("dynamodb")
s3 = boto3.client("s3")
SLOTS = dynamodb.Table(os.environ["SLOTS_TABLE"])
APPOINTMENTS = dynamodb.Table(os.environ["APPOINTMENTS_TABLE"])
QUEUE = dynamodb.Table(os.environ["QUEUE_TABLE"])
REPORTS_BUCKET = os.environ.get("REPORTS_BUCKET", "")

AVG_CONSULT_MIN = 10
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


def _slots_pk(hospital_id, doctor_id, date):
    return f"{hospital_id}#{doctor_id}#{date}"


def _queue_pk(hospital_id, doctor_id, date):
    return f"{hospital_id}#{doctor_id}#{date}"


def _waiting_time(patients_ahead):
    return int(patients_ahead) * AVG_CONSULT_MIN


def _queue_items(hospital_id, doctor_id, date):
    out = QUEUE.query(
        KeyConditionExpression="PK = :pk",
        ExpressionAttributeValues={":pk": _queue_pk(hospital_id, doctor_id, date)},
    )
    items = sorted(out.get("Items", []), key=lambda x: x.get("SK", ""))
    return [i for i in items if i.get("status") == "waiting"]


def _next_token(hospital_id, doctor_id, date):
    out = QUEUE.query(
        KeyConditionExpression="PK = :pk",
        ExpressionAttributeValues={":pk": _queue_pk(hospital_id, doctor_id, date)},
    )
    tokens = [int(i["SK"]) for i in out.get("Items", []) if str(i.get("SK", "")).isdigit()]
    return (max(tokens) + 1) if tokens else 1


def book(event):
    """POST /appointments - conditional transaction, no double booking."""
    data = _body(event)
    hospital_id = data.get("hospitalId")
    doctor_id = data.get("doctorId")
    date = data.get("date")
    time = data.get("time")
    patient_id = data.get("patientId", "demo-patient-1")
    patient_name = data.get("patientName", "Demo Patient")
    if not all([hospital_id, doctor_id, date, time]):
        return _resp(400, {"error": "hospitalId, doctorId, date and time are required"})
    appointment_id = str(uuid.uuid4())
    slot_pk = _slots_pk(hospital_id, doctor_id, date)

    # Token = next unused token number for this doctor+date.
    waiting = _queue_items(hospital_id, doctor_id, date)
    patients_ahead = len(waiting)
    position = patients_ahead + 1
    token = _next_token(hospital_id, doctor_id, date)
    token_str = f"{token:03d}"
    try:
        dynamodb.meta.client.transact_write_items(
            TransactItems=[
                {
                    "Update": {
                        "TableName": SLOTS.table_name,
                        "Key": {"PK": slot_pk, "SK": time},
                        # Fails if the slot is already booked - this is the
                        # double-booking guard. Second write gets
                        # TransactionCanceledException.
                        "ConditionExpression": "attribute_exists(PK) AND #s = :free",
                        "UpdateExpression": "SET #s = :booked, appointmentId = :aid",
                        "ExpressionAttributeNames": {"#s": "status"},
                        "ExpressionAttributeValues": {
                            ":free": "free",
                            ":booked": "booked",
                            ":aid": appointment_id,
                        },
                    }
                },
                {
                    "Put": {
                        "TableName": APPOINTMENTS.table_name,
                        "Item": {
                            "appointmentId": appointment_id,
                            "hospitalId": hospital_id,
                            "doctorId": doctor_id,
                            "patientId": patient_id,
                            "patientName": patient_name,
                            "date": date,
                            "time": time,
                            "status": "booked",
                            "token": token_str,
                        },
                        "ConditionExpression": "attribute_not_exists(appointmentId)",
                    }
                },
                {
                    "Put": {
                        "TableName": QUEUE.table_name,
                        "Item": {
                            "PK": _queue_pk(hospital_id, doctor_id, date),
                            "SK": token_str,
                            "hospitalId": hospital_id,
                            "doctorId": doctor_id,
                            "date": date,
                            "token": token_str,
                            "appointmentId": appointment_id,
                            "patientId": patient_id,
                            "patientName": patient_name,
                            "status": "waiting",
                            "version": 1,
                        },
                    }
                },
            ]
        )
    except ClientError as e:
        if e.response["Error"]["Code"] in ("TransactionCanceledException", "ConditionalCheckFailedException"):
            return _resp(409, {"error": "Slot already booked. Pick another slot."})
        return _resp(500, {"error": str(e)})
    return _resp(201, {
        "appointmentId": appointment_id,
        "token": token_str,
        "status": "booked",
        "position": position,
        "patientsAhead": patients_ahead,
        "waitingTimeMinutes": _waiting_time(patients_ahead),
        "message": "Booked. Waiting time = patients ahead x 10 minutes.",
    })


def get_slots(event):
    """GET /slots?hospitalId=&doctorId=&date= - free slots only in the UI."""
    q = event.get("queryStringParameters") or {}
    hospital_id = q.get("hospitalId")
    doctor_id = q.get("doctorId")
    date = q.get("date")
    if not all([hospital_id, doctor_id, date]):
        return _resp(400, {"error": "hospitalId, doctorId and date are required"})
    out = SLOTS.query(
        KeyConditionExpression="PK = :pk",
        ExpressionAttributeValues={":pk": _slots_pk(hospital_id, doctor_id, date)},
    )
    slots = sorted(out.get("Items", []), key=lambda x: x.get("SK", ""))
    return _resp(200, {"slots": slots})


def get_queue(event):
    """GET /queue?hospitalId=&doctorId=&date= - live queue + waiting time."""
    q = event.get("queryStringParameters") or {}
    hospital_id = q.get("hospitalId")
    doctor_id = q.get("doctorId")
    date = q.get("date")
    if not all([hospital_id, doctor_id, date]):
        return _resp(400, {"error": "hospitalId, doctorId and date are required"})
    waiting = _queue_items(hospital_id, doctor_id, date)
    result = []
    for i, item in enumerate(waiting):
        result.append({
            "token": item.get("token"),
            "patientName": item.get("patientName"),
            "status": item.get("status"),
            "position": i + 1,
            "patientsAhead": i,
            "waitingTimeMinutes": _waiting_time(i),
        })
    return _resp(200, {"queue": result, "count": len(result)})


def get_queue_token(event):
    """GET /queue/{token} - one patient: my position and waiting time."""
    path = event.get("pathParameters") or {}
    token = path.get("token")
    q = event.get("queryStringParameters") or {}
    hospital_id = q.get("hospitalId")
    doctor_id = q.get("doctorId")
    date = q.get("date")
    if not all([hospital_id, doctor_id, date, token]):
        return _resp(400, {"error": "hospitalId, doctorId, date and token are required"})
    waiting = _queue_items(hospital_id, doctor_id, date)
    for i, item in enumerate(waiting):
        if item.get("token") == token:
            return _resp(200, {
                "token": token,
                "position": i + 1,
                "patientsAhead": i,
                "waitingTimeMinutes": _waiting_time(i),
                "status": item.get("status"),
            })
    return _resp(404, {"error": "Token not in waiting queue"})


def cancel(event):
    """PUT /appointments/{id}/cancel - frees the slot at once."""
    path = event.get("pathParameters") or {}
    appointment_id = path.get("id")
    if not appointment_id:
        return _resp(400, {"error": "appointment id is required"})
    item = APPOINTMENTS.get_item(Key={"appointmentId": appointment_id}).get("Item")
    if not item:
        return _resp(404, {"error": "Appointment not found"})
    if item.get("status") == "cancelled":
        return _resp(200, {"appointmentId": appointment_id, "status": "cancelled"})
    slot_pk = _slots_pk(item["hospitalId"], item["doctorId"], item["date"])
    try:
        dynamodb.meta.client.transact_write_items(TransactItems=[
            {"Update": {"TableName": APPOINTMENTS.table_name,
                        "Key": {"appointmentId": appointment_id},
                        "UpdateExpression": "SET #s = :c",
                        "ExpressionAttributeNames": {"#s": "status"},
                        "ExpressionAttributeValues": {":c": "cancelled"}}},
            {"Update": {"TableName": SLOTS.table_name,
                        "Key": {"PK": slot_pk, "SK": item["time"]},
                        "UpdateExpression": "SET #s = :f REMOVE appointmentId",
                        "ExpressionAttributeNames": {"#s": "status"},
                        "ExpressionAttributeValues": {":f": "free"}}},
            {"Update": {"TableName": QUEUE.table_name,
                        "Key": {"PK": _queue_pk(item["hospitalId"], item["doctorId"], item["date"]),
                                "SK": item["token"]},
                        "UpdateExpression": "SET #s = :c",
                        "ExpressionAttributeNames": {"#s": "status"},
                        "ExpressionAttributeValues": {":c": "cancelled"}}},
        ])
    except ClientError as e:
        return _resp(500, {"error": str(e)})
    return _resp(200, {"appointmentId": appointment_id, "status": "cancelled",
                        "message": "Slot freed at once. Next patient moves up."})


def reschedule(event):
    """PUT /appointments/{id}/reschedule - transaction, old slot free, new slot booked."""
    path = event.get("pathParameters") or {}
    appointment_id = path.get("id")
    data = _body(event)
    new_date = data.get("date")
    new_time = data.get("time")
    if not appointment_id or not new_date or not new_time:
        return _resp(400, {"error": "appointment id, date and time are required"})
    item = APPOINTMENTS.get_item(Key={"appointmentId": appointment_id}).get("Item")
    if not item:
        return _resp(404, {"error": "Appointment not found"})
    old_pk = _slots_pk(item["hospitalId"], item["doctorId"], item["date"])
    new_pk = _slots_pk(item["hospitalId"], item["doctorId"], new_date)
    try:
        dynamodb.meta.client.transact_write_items(TransactItems=[
            {"Update": {"TableName": SLOTS.table_name,
                        "Key": {"PK": new_pk, "SK": new_time},
                        "ConditionExpression": "attribute_exists(PK) AND #s = :free",
                        "UpdateExpression": "SET #s = :booked, appointmentId = :aid",
                        "ExpressionAttributeNames": {"#s": "status"},
                        "ExpressionAttributeValues": {":free": "free", ":booked": "booked", ":aid": appointment_id}}},
            {"Update": {"TableName": SLOTS.table_name,
                        "Key": {"PK": old_pk, "SK": item["time"]},
                        "UpdateExpression": "SET #s = :f REMOVE appointmentId",
                        "ExpressionAttributeNames": {"#s": "status"},
                        "ExpressionAttributeValues": {":f": "free"}}},
            {"Update": {"TableName": APPOINTMENTS.table_name,
                        "Key": {"appointmentId": appointment_id},
                        "UpdateExpression": "SET #d = :d, #t = :t",
                        "ExpressionAttributeNames": {"#d": "date", "#t": "time"},
                        "ExpressionAttributeValues": {":d": new_date, ":t": new_time}}},
        ])
    except ClientError as e:
        if e.response["Error"]["Code"] == "TransactionCanceledException":
            return _resp(409, {"error": "New slot already booked. Pick another slot."})
        return _resp(500, {"error": str(e)})
    return _resp(200, {"appointmentId": appointment_id, "status": "booked",
                        "date": new_date, "time": new_time})


def list_appointments(event):
    """GET /appointments?patientId= - patient appointment history & reports."""
    q = event.get("queryStringParameters") or {}
    patient_id = (q.get("patientId") or "").strip()
    if not patient_id:
        return _resp(400, {"error": "patientId is required"})
    out = APPOINTMENTS.query(
        IndexName="PatientIndex",
        KeyConditionExpression=Key("patientId").eq(patient_id),
    )
    items = sorted(
        out.get("Items", []),
        key=lambda x: (x.get("date", ""), x.get("time", "")),
        reverse=True,
    )
    return _resp(200, {"appointments": items, "count": len(items)})


def mark_no_show(event):
    """PUT /appointments/{id}/no-show - doctor marks patient as no-show."""
    path = event.get("pathParameters") or {}
    appointment_id = path.get("id")
    if not appointment_id:
        return _resp(400, {"error": "appointment id is required"})
    item = APPOINTMENTS.get_item(Key={"appointmentId": appointment_id}).get("Item")
    if not item:
        return _resp(404, {"error": "Appointment not found"})
    try:
        dynamodb.meta.client.transact_write_items(TransactItems=[
            {"Update": {"TableName": APPOINTMENTS.table_name,
                        "Key": {"appointmentId": appointment_id},
                        "UpdateExpression": "SET #s = :ns",
                        "ExpressionAttributeNames": {"#s": "status"},
                        "ExpressionAttributeValues": {":ns": "no-show"}}},
            {"Update": {"TableName": QUEUE.table_name,
                        "Key": {"PK": _queue_pk(item["hospitalId"], item["doctorId"], item["date"]),
                                "SK": item["token"]},
                        "UpdateExpression": "SET #s = :ns",
                        "ExpressionAttributeNames": {"#s": "status"},
                        "ExpressionAttributeValues": {":ns": "no-show"}}},
        ])
    except ClientError as e:
        return _resp(500, {"error": str(e)})
    return _resp(200, {"appointmentId": appointment_id, "status": "no-show"})


def upload_report(event):
    """POST /appointments/{id}/report - store private S3 consultation report."""
    if not REPORTS_BUCKET:
        return _resp(500, {"error": "REPORTS_BUCKET is not configured"})
    path = event.get("pathParameters") or {}
    appointment_id = path.get("id")
    if not appointment_id:
        return _resp(400, {"error": "appointment id is required"})
    item = APPOINTMENTS.get_item(Key={"appointmentId": appointment_id}).get("Item")
    if not item:
        return _resp(404, {"error": "Appointment not found"})
    data = _body(event)
    raw_name = (data.get("fileName") or "consultation-note.txt").strip()
    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", raw_name) or "report.txt"
    content_type = data.get("contentType") or "text/plain"
    note = (data.get("note") or "").strip()
    content_b64 = data.get("contentBase64")
    if content_b64:
        try:
            body_bytes = base64.b64decode(content_b64)
        except Exception:
            return _resp(400, {"error": "Invalid base64 file content"})
    else:
        if not note:
            return _resp(400, {"error": "Provide a file or clinical note to upload"})
        body_bytes = note.encode("utf-8")
    key = f"reports/{appointment_id}/{safe_name}"
    s3.put_object(
        Bucket=REPORTS_BUCKET,
        Key=key,
        Body=body_bytes,
        ContentType=content_type,
        ServerSideEncryption="AES256",
    )
    uploaded_at = datetime.datetime.utcnow().isoformat() + "Z"
    APPOINTMENTS.update_item(
        Key={"appointmentId": appointment_id},
        UpdateExpression="SET reportKey = :k, reportName = :n, reportNote = :note, reportUploadedAt = :ts",
        ExpressionAttributeValues={
            ":k": key,
            ":n": safe_name,
            ":note": note,
            ":ts": uploaded_at,
        },
    )
    url = s3.generate_presigned_url(
        "get_object",
        Params={"Bucket": REPORTS_BUCKET, "Key": key},
        ExpiresIn=900,
    )
    return _resp(201, {
        "appointmentId": appointment_id,
        "reportName": safe_name,
        "reportNote": note,
        "reportUploadedAt": uploaded_at,
        "downloadUrl": url,
    })


def get_report(event):
    """GET /appointments/{id}/report - return presigned download URL for report."""
    if not REPORTS_BUCKET:
        return _resp(500, {"error": "REPORTS_BUCKET is not configured"})
    path = event.get("pathParameters") or {}
    appointment_id = path.get("id")
    if not appointment_id:
        return _resp(400, {"error": "appointment id is required"})
    item = APPOINTMENTS.get_item(Key={"appointmentId": appointment_id}).get("Item")
    if not item or not item.get("reportKey"):
        return _resp(404, {"error": "No report uploaded for this appointment"})
    url = s3.generate_presigned_url(
        "get_object",
        Params={"Bucket": REPORTS_BUCKET, "Key": item["reportKey"]},
        ExpiresIn=900,
    )
    return _resp(200, {
        "appointmentId": appointment_id,
        "reportName": item.get("reportName"),
        "reportNote": item.get("reportNote", ""),
        "reportUploadedAt": item.get("reportUploadedAt"),
        "downloadUrl": url,
    })


def lambda_handler(event, context):
    method = event.get("httpMethod") or event.get("requestContext", {}).get("http", {}).get("method", "")
    path = event.get("path") or event.get("requestContext", {}).get("http", {}).get("path", "")
    route_key = event.get("requestContext", {}).get("routeKey", "")
    key = route_key or f"{method} {path}"
    if method == "POST" and path == "/appointments":
        return book(event)
    if method == "GET" and path == "/appointments":
        return list_appointments(event)
    if method == "GET" and path == "/slots":
        return get_slots(event)
    if method == "GET" and path == "/queue":
        return get_queue(event)
    if method == "GET" and path.startswith("/queue/"):
        return get_queue_token(event)
    if method == "PUT" and path.endswith("/cancel"):
        return cancel(event)
    if method == "PUT" and path.endswith("/reschedule"):
        return reschedule(event)
    if method == "PUT" and path.endswith("/no-show"):
        return mark_no_show(event)
    if method == "POST" and path.endswith("/report"):
        return upload_report(event)
    if method == "GET" and path.endswith("/report"):
        return get_report(event)
    if "POST /appointments" in key:
        return book(event)
    if "GET /appointments" in key:
        return list_appointments(event)
    if "GET /slots" in key:
        return get_slots(event)
    if "GET /queue" in key and "{token}" not in key:
        return get_queue(event)
    return _resp(404, {"error": f"Route not found: {key}"})
