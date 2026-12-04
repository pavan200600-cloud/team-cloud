"""notify-fn: notifications (MVP stub, honest scope).

Full design: SNS for SMS, SES for email, EventBridge Scheduler for
the 10-minute-before-turn reminder. In this MVP this function only
logs the notification and returns what WOULD be sent.
SMS in India needs DLT registration - do not claim live SMS works
unless you have registered it. Use this endpoint to show the alert
text in the demo UI instead.
"""
import json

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
    message = (
        f"Reminder: your turn with Dr. {data.get('doctorId', 'Demo')} "
        f"is in {data.get('waitingTimeMinutes', 10)} minutes. "
        f"Token {data.get('token', '-')}. Please join the video link."
    )
    print(f"NOTIFY (demo only, no SMS/SES sent): {message}")
    return {
        "statusCode": 200,
        "headers": HEADERS,
        "body": json.dumps({
            "sent": False,
            "channel": "demo-log-only",
            "message": message,
            "note": "Demo only. Real SNS/SES/EventBridge reminders are designed, not deployed in the MVP.",
        }),
    }
