"""consult-fn: video join.

MVP HONESTY: real Amazon Chime SDK video is DESIGNED ONLY and is
NOT deployed in this MVP. This function returns a DEMO video link.
Lambda would only create a Chime meeting + attendee tokens in the
full design; media never passes through Lambda.
Do not present this link as a real Chime call in the demo.
"""
import json
import uuid

HEADERS = {
    "Content-Type": "application/json",
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET,POST,PUT",
    "Access-Control-Allow-Headers": "*",
}


def lambda_handler(event, context):
    try:
        data = json.loads(event.get("body") or "{}")
    except json.JSONDecodeError:
        data = {}
    meeting_id = str(uuid.uuid4())[:8]
    return {
        "statusCode": 200,
        "headers": HEADERS,
        "body": json.dumps({
            "appointmentId": data.get("appointmentId"),
            "meetingId": meeting_id,
            "meetingUrl": f"https://example.com/demo-video/{meeting_id}",
            "note": "Demo video link only. Real Amazon Chime SDK is designed, not deployed in the Round 2 MVP.",
        }),
    }
