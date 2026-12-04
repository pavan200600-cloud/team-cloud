"""queue-fn: join queue + Doctor clicks NEXT (atomic).

NEXT is atomic: only one call can move a waiting patient to
in-consult, enforced by ConditionExpression status=waiting and a
version number. Two doctors / two fast clicks cannot take the
same patient.
Waiting time = patients_ahead * 10 minutes.
"""
import json
import os

import boto3
from botocore.exceptions import ClientError

dynamodb = boto3.resource("dynamodb")
QUEUE = dynamodb.Table(os.environ["QUEUE_TABLE"])
APPOINTMENTS = dynamodb.Table(os.environ["APPOINTMENTS_TABLE"])
SLOTS = dynamodb.Table(os.environ["SLOTS_TABLE"])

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


def _pk(hospital_id, doctor_id, date):
    return f"{hospital_id}#{doctor_id}#{date}"


def join_queue(event):
    """POST /queue/join - used if a queue entry must be added separately."""
    data = _body(event)
    hospital_id, doctor_id, date = data.get("hospitalId"), data.get("doctorId"), data.get("date")
    appointment_id = data.get("appointmentId")
    if not all([hospital_id, doctor_id, date, appointment_id]):
        return _resp(400, {"error": "hospitalId, doctorId, date and appointmentId are required"})
    out = QUEUE.query(
        KeyConditionExpression="PK = :pk",
        ExpressionAttributeValues={":pk": _pk(hospital_id, doctor_id, date)},
    )
    waiting = [i for i in out.get("Items", []) if i.get("status") == "waiting"]
    token = f"{len(waiting) + 1:03d}"
    QUEUE.put_item(Item={
        "PK": _pk(hospital_id, doctor_id, date), "SK": token,
        "hospitalId": hospital_id, "doctorId": doctor_id, "date": date,
        "token": token, "appointmentId": appointment_id,
        "patientId": data.get("patientId", "demo-patient-1"),
        "patientName": data.get("patientName", "Demo Patient"),
        "status": "waiting", "version": 1,
    })
    return _resp(201, {"token": token, "position": len(waiting) + 1,
                        "waitingTimeMinutes": len(waiting) * AVG_CONSULT_MIN})


def next_patient(event):
    """POST /queue/next - Doctor clicks NEXT. Atomic transition."""
    data = _body(event)
    hospital_id, doctor_id, date = data.get("hospitalId"), data.get("doctorId"), data.get("date")
    if not all([hospital_id, doctor_id, date]):
        return _resp(400, {"error": "hospitalId, doctorId and date are required"})
    out = QUEUE.query(
        KeyConditionExpression="PK = :pk",
        ExpressionAttributeValues={":pk": _pk(hospital_id, doctor_id, date)},
    )
    waiting = sorted(
        [i for i in out.get("Items", []) if i.get("status") == "waiting"],
        key=lambda x: x.get("SK", ""),
    )
    if not waiting:
        return _resp(200, {"message": "Queue is empty. No next patient.", "next": None})
    first = waiting[0]
    try:
        QUEUE.update_item(
            Key={"PK": first["PK"], "SK": first["SK"]},
            ConditionExpression="#s = :w AND #v = :v",
            UpdateExpression="SET #s = :inconsult, #v = #v + :one",
            ExpressionAttributeNames={"#s": "status", "#v": "version"},
            ExpressionAttributeValues={":w": "waiting", ":inconsult": "in-consult",
                                       ":v": first.get("version", 1), ":one": 1},
        )
    except ClientError as e:
        if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return _resp(409, {"error": "Patient was already taken. Click Next again."})
        return _resp(500, {"error": str(e)})
    # Mark any previous in-consult entry for this doctor+date as completed.
    for prev in out.get("Items", []):
        if prev.get("status") == "in-consult" and prev.get("SK") != first["SK"]:
            try:
                QUEUE.update_item(
                    Key={"PK": prev["PK"], "SK": prev["SK"]},
                    UpdateExpression="SET #s = :done",
                    ExpressionAttributeNames={"#s": "status"},
                    ExpressionAttributeValues={":done": "completed"},
                )
                if prev.get("appointmentId"):
                    APPOINTMENTS.update_item(
                        Key={"appointmentId": prev["appointmentId"]},
                        UpdateExpression="SET #s = :done",
                        ExpressionAttributeNames={"#s": "status"},
                        ExpressionAttributeValues={":done": "completed"},
                    )
            except ClientError:
                pass
    # Waiting time for everyone still waiting, recalculated now.
    remaining = waiting[1:]
    queue_now = [{
        "token": item.get("token"),
        "patientName": item.get("patientName"),
        "position": i + 1,
        "waitingTimeMinutes": i * AVG_CONSULT_MIN,
    } for i, item in enumerate(remaining)]
    return _resp(200, {
        "next": {
            "token": first.get("token"),
            "patientName": first.get("patientName"),
            "patientId": first.get("patientId", "demo-patient-1"),
            "appointmentId": first.get("appointmentId"),
            "status": "in-consult",
        },
        "queue": queue_now,
        "message": "Next patient called. Waiting time recalculated: patients ahead x 10 min.",
    })


def lambda_handler(event, context):
    method = event.get("httpMethod") or event.get("requestContext", {}).get("http", {}).get("method", "")
    path = event.get("path") or event.get("requestContext", {}).get("http", {}).get("path", "")
    if method == "POST" and path == "/queue/next":
        return next_patient(event)
    if method == "POST" and path == "/queue/join":
        return join_queue(event)
    return _resp(404, {"error": f"Route not found: {method} {path}"})
