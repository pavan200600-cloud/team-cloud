"""auth-fn: Role-based authentication & mobile-verified registration.

Uses SlotsTable (PK='AUTH#USER', 'AUTH#MOBILE', 'AUTH#OTP') so no extra DynamoDB
table is needed, PBKDF2-HMAC-SHA256 password hashing, and HMAC-SHA256 signed tokens.
Registration IDs (TCC-YYMM-XXXXXX, DOC-YYMM-XXXXXX, HOSP-YYMM-XXXXXX) are generated
only after mobile OTP verification.
"""
import base64
import datetime
import hashlib
import hmac
import json
import os
import re
import secrets
import time

import boto3
from botocore.exceptions import ClientError

dynamodb = boto3.resource("dynamodb")
SLOTS = dynamodb.Table(os.environ["SLOTS_TABLE"])
AUTH_SECRET = os.environ.get("AUTH_SECRET", "team-cloud-teleconsult-mvp-secret-2026")

HEADERS = {
    "Content-Type": "application/json",
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET,POST,PUT,OPTIONS",
    "Access-Control-Allow-Headers": "*",
}

DEFAULT_USERS = [
    {"role": "patient", "userId": "demo-patient-1", "password": "patient123", "name": "Asha Kulkarni", "hospitalId": "H1", "doctorId": ""},
    {"role": "patient", "userId": "demo-patient-2", "password": "patient123", "name": "Rohan Verma", "hospitalId": "H1", "doctorId": ""},
    {"role": "doctor", "userId": "dr-ananya", "password": "doctor123", "name": "Dr. Ananya", "hospitalId": "H1", "doctorId": "dr-ananya"},
    {"role": "doctor", "userId": "dr-ravi", "password": "doctor123", "name": "Dr. Ravi", "hospitalId": "H1", "doctorId": "dr-ravi"},
    {"role": "hospital", "userId": "hosp-h1", "password": "hospital123", "name": "Chigateri District Hospital, Davanagere", "hospitalId": "H1", "doctorId": ""},
    {"role": "hospital", "userId": "hosp-h2", "password": "hospital123", "name": "Bapuji Hospital, Davanagere", "hospitalId": "H2", "doctorId": ""},
    {"role": "hospital", "userId": "hosp-h3", "password": "hospital123", "name": "SSIMS, Davanagere", "hospitalId": "H3", "doctorId": ""},
    {"role": "hospital", "userId": "hosp-h4", "password": "hospital123", "name": "Arogya Central Hospital, Bengaluru", "hospitalId": "H4", "doctorId": ""},
    {"role": "hospital", "userId": "hosp-h5", "password": "hospital123", "name": "Mysuru Heritage Health Hospital, Mysuru", "hospitalId": "H5", "doctorId": ""},
    {"role": "admin", "userId": "admin", "password": "admin123", "name": "State Health Platform Admin", "hospitalId": "", "doctorId": ""},
]


def _resp(status, body):
    return {"statusCode": status, "headers": HEADERS, "body": json.dumps(body, default=str)}


def _body(event):
    try:
        return json.loads(event.get("body") or "{}")
    except json.JSONDecodeError:
        return {}


def _normalize_mobile(raw: str) -> str | None:
    digits = re.sub(r"\D+", "", raw or "")
    if len(digits) == 10:
        return f"+91{digits}"
    return None


def _hash_password(password: str, salt: str | None = None) -> tuple[str, str]:
    salt = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100000)
    return salt, dk.hex()


def _verify_password(password: str, salt: str, expected_hex: str) -> bool:
    _, actual = _hash_password(password, salt)
    return hmac.compare_digest(actual, expected_hex)


def _hash_otp(mobile: str, otp: str) -> str:
    return hashlib.sha256(f"{AUTH_SECRET}:{mobile}:{otp}".encode("utf-8")).hexdigest()


def _b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64u(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


def _sign_payload(payload: dict) -> str:
    p_b64 = _b64u(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    sig = hmac.new(AUTH_SECRET.encode("utf-8"), p_b64.encode("ascii"), hashlib.sha256).digest()
    return f"{p_b64}.{_b64u(sig)}"


def _verify_payload(token: str) -> dict | None:
    if not token or "." not in token:
        return None
    p_b64, s_b64 = token.split(".", 1)
    expected = hmac.new(AUTH_SECRET.encode("utf-8"), p_b64.encode("ascii"), hashlib.sha256).digest()
    try:
        if not hmac.compare_digest(expected, _unb64u(s_b64)):
            return None
        payload = json.loads(_unb64u(p_b64).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        return payload
    except Exception:
        return None


def _sign_token(user: dict) -> str:
    return _sign_payload({
        "role": user["role"],
        "userId": user["userId"],
        "name": user["name"],
        "hospitalId": user.get("hospitalId", ""),
        "doctorId": user.get("doctorId", ""),
        "mobile": user.get("mobile", ""),
        "mobileVerified": bool(user.get("mobileVerified", False)),
        "exp": int(time.time()) + 86400,
    })


def _ensure_demo_user(role: str, user_id: str):
    for d in DEFAULT_USERS:
        if d["role"] == role and d["userId"] == user_id:
            salt, pwd_hash = _hash_password(d["password"])
            item = {
                "PK": "AUTH#USER",
                "SK": f"{role}#{user_id}",
                "role": role,
                "userId": user_id,
                "name": d["name"],
                "hospitalId": d["hospitalId"],
                "doctorId": d["doctorId"],
                "salt": salt,
                "passwordHash": pwd_hash,
            }
            try:
                SLOTS.put_item(Item=item, ConditionExpression="attribute_not_exists(PK)")
            except ClientError:
                pass
            return


def send_otp(event):
    """POST /auth/send-otp - issues a 6-digit OTP bound to the 10-digit mobile number."""
    data = _body(event)
    mobile = _normalize_mobile(data.get("mobile", ""))
    if not mobile:
        return _resp(400, {"error": "Mobile number must be exactly 10 digits."})
    otp = f"{secrets.randbelow(900000) + 100000}"
    expires_at = int(time.time()) + 300
    SLOTS.put_item(Item={
        "PK": "AUTH#OTP",
        "SK": mobile,
        "mobile": mobile,
        "otpHash": _hash_otp(mobile, otp),
        "expiresAt": expires_at,
        "verified": False,
    })
    print(f"OTP generated for {mobile}: {otp} (in-app delivery; DLT SMS not registered)")
    return _resp(200, {
        "sent": True,
        "mobile": mobile,
        "expiresInSeconds": 300,
        "verificationCode": otp,
        "channel": "in-app-otp",
        "message": f"Verification code sent for {mobile}.",
    })


def verify_otp(event):
    """POST /auth/verify-otp - verifies OTP and returns a short-lived verificationToken."""
    data = _body(event)
    mobile = _normalize_mobile(data.get("mobile", ""))
    otp = str(data.get("otp") or "").strip()
    if not mobile or len(otp) != 6:
        return _resp(400, {"error": "Valid mobile number and 6-digit OTP are required."})
    record = SLOTS.get_item(Key={"PK": "AUTH#OTP", "SK": mobile}).get("Item")
    if not record:
        return _resp(400, {"error": "No OTP requested for this mobile number."})
    if int(record.get("expiresAt", 0)) < int(time.time()):
        return _resp(400, {"error": "OTP expired. Please request a new code."})
    if not hmac.compare_digest(_hash_otp(mobile, otp), record.get("otpHash", "")):
        return _resp(401, {"error": "Invalid OTP code."})

    SLOTS.update_item(
        Key={"PK": "AUTH#OTP", "SK": mobile},
        UpdateExpression="SET verified = :v",
        ExpressionAttributeValues={":v": True},
    )
    v_token = _sign_payload({
        "purpose": "otp_verified",
        "mobile": mobile,
        "exp": int(time.time()) + 600,
    })
    return _resp(200, {
        "verified": True,
        "mobile": mobile,
        "verificationToken": v_token,
    })


def login(event):
    data = _body(event)
    role = (data.get("role") or "").strip().lower()
    raw_id = (data.get("userId") or "").strip()
    password = data.get("password") or ""
    if role not in ("patient", "doctor", "hospital", "admin") or not raw_id or not password:
        return _resp(400, {"error": "role, userId and password are required"})

    user_id = raw_id
    upper_id = raw_id.upper()
    if re.match(r"^(TCC|DOC|HOSP)-\d{4}-[A-Z0-9]+$", upper_id):
        user_id = upper_id
    else:
        norm_mobile = _normalize_mobile(raw_id)
        if norm_mobile and not raw_id.lower().startswith(("demo-", "dr-", "hosp-")):
            mobile_rec = (
                SLOTS.get_item(Key={"PK": "AUTH#MOBILE", "SK": f"{role}#{norm_mobile}"}).get("Item")
                or SLOTS.get_item(Key={"PK": "AUTH#MOBILE", "SK": norm_mobile}).get("Item")
            )
            if mobile_rec and mobile_rec.get("userId"):
                user_id = mobile_rec["userId"]
        elif role in ("doctor", "hospital"):
            user_id = raw_id.lower()

    _ensure_demo_user(role, user_id)
    item = SLOTS.get_item(Key={"PK": "AUTH#USER", "SK": f"{role}#{user_id}"}).get("Item")
    if not item or not _verify_password(password, item["salt"], item["passwordHash"]):
        return _resp(401, {"error": "Invalid ID/mobile or password for the selected role."})

    user = {
        "role": item["role"],
        "userId": item["userId"],
        "name": item["name"],
        "hospitalId": item.get("hospitalId", ""),
        "doctorId": item.get("doctorId", ""),
        "mobile": item.get("mobile", ""),
        "mobileVerified": bool(item.get("mobileVerified", False)),
    }
    return _resp(200, {"token": _sign_token(user), "user": user})


def register(event):
    """POST /auth/register - generates a Registration ID after mobile verification."""
    data = _body(event)
    role = (data.get("role") or "patient").strip().lower()
    if role not in ("patient", "doctor", "hospital"):
        return _resp(400, {"error": "Registration is available for patient, doctor, or hospital roles."})

    v_token = (data.get("verificationToken") or "").strip()
    name = (data.get("name") or "").strip()
    password = data.get("password") or ""
    hospital_id = (data.get("hospitalId") or "H1").strip()
    dept = (data.get("dept") or "General Medicine").strip()

    verified_payload = _verify_payload(v_token)
    if not verified_payload or verified_payload.get("purpose") != "otp_verified":
        return _resp(403, {"error": "Mobile number verification is required before generating a Registration ID."})
    mobile = verified_payload.get("mobile", "")

    if not name or len(password) < 4:
        return _resp(400, {"error": "Full name and password (minimum 4 characters) are required."})

    existing_role_mobile = SLOTS.get_item(Key={"PK": "AUTH#MOBILE", "SK": f"{role}#{mobile}"}).get("Item")
    existing_legacy_mobile = SLOTS.get_item(Key={"PK": "AUTH#MOBILE", "SK": mobile}).get("Item") if role == "patient" else None
    existing_mobile = existing_role_mobile or existing_legacy_mobile
    if existing_mobile and existing_mobile.get("userId"):
        return _resp(409, {"error": f"Mobile {mobile} is already registered as {role} with ID {existing_mobile['userId']}. Please sign in."})

    tag = {"patient": "TCC", "doctor": "DOC", "hospital": "HOSP"}[role]
    prefix = f"{tag}-{datetime.date.today().strftime('%y%m')}"
    salt, pwd_hash = _hash_password(password)
    reg_id = None
    doctor_id = ""
    for _ in range(5):
        candidate = f"{prefix}-{secrets.token_hex(3).upper()}"
        doctor_id = candidate.lower() if role == "doctor" else ""
        item = {
            "PK": "AUTH#USER",
            "SK": f"{role}#{candidate}",
            "role": role,
            "userId": candidate,
            "name": name,
            "mobile": mobile,
            "mobileVerified": True,
            "hospitalId": hospital_id,
            "doctorId": doctor_id,
            "salt": salt,
            "passwordHash": pwd_hash,
        }
        try:
            SLOTS.put_item(Item=item, ConditionExpression="attribute_not_exists(PK)")
            reg_id = candidate
            break
        except ClientError as e:
            if e.response["Error"]["Code"] != "ConditionalCheckFailedException":
                return _resp(500, {"error": str(e)})
    if not reg_id:
        return _resp(500, {"error": "Could not allocate a unique Registration ID. Please retry."})

    SLOTS.put_item(Item={
        "PK": "AUTH#MOBILE",
        "SK": f"{role}#{mobile}",
        "mobile": mobile,
        "userId": reg_id,
        "role": role,
    })

    if role == "doctor":
        SLOTS.put_item(Item={
            "PK": "META#DOCTORS",
            "SK": f"{hospital_id}#{doctor_id}",
            "hospitalId": hospital_id,
            "doctorId": doctor_id,
            "name": name,
            "dept": dept,
            "avgMin": 10,
        })

    user = {
        "role": role,
        "userId": reg_id,
        "name": name,
        "mobile": mobile,
        "mobileVerified": True,
        "hospitalId": hospital_id,
        "doctorId": doctor_id,
    }
    return _resp(201, {
        "token": _sign_token(user),
        "registrationId": reg_id,
        "user": user,
    })


def me(event):
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    auth = headers.get("authorization", "")
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    payload = _verify_payload(token)
    if not payload:
        return _resp(401, {"error": "Invalid or expired session token"})
    return _resp(200, {"user": payload})


def lambda_handler(event, context):
    method = event.get("httpMethod") or event.get("requestContext", {}).get("http", {}).get("method", "")
    path = event.get("path") or event.get("requestContext", {}).get("http", {}).get("path", "")
    if method == "POST" and path == "/auth/send-otp":
        return send_otp(event)
    if method == "POST" and path == "/auth/verify-otp":
        return verify_otp(event)
    if method == "POST" and path == "/auth/login":
        return login(event)
    if method == "POST" and path == "/auth/register":
        return register(event)
    if method == "GET" and path == "/auth/me":
        return me(event)
    return _resp(404, {"error": f"Route not found: {method} {path}"})
