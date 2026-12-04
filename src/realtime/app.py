"""realtime-fn: WebSocket $connect / $disconnect / $default + DynamoDB Streams.

Flow (headline feature):
  Queue table change -> DynamoDB Stream -> this Lambda
  -> API Gateway Management API post_to_connection -> connected clients
  -> frontend updates queue position + waiting time, no refresh.

Connections are stored in the Connections table with a TTL
(1 hour). If WS_ENDPOINT is not set yet, stream events are logged
and skipped - the HTTP GET /queue fallback in the frontend still works.
"""
import json
import os
import time

import boto3
from botocore.exceptions import ClientError

dynamodb = boto3.resource("dynamodb")
CONNECTIONS = dynamodb.Table(os.environ["CONNECTIONS_TABLE"])
QUEUE = dynamodb.Table(os.environ["QUEUE_TABLE"])

AVG_CONSULT_MIN = 10


def _connections_for(hospital_id, doctor_id):
    out = CONNECTIONS.scan()
    result = []
    for item in out.get("Items", []):
        if item.get("hospitalId") == hospital_id and item.get("doctorId") == doctor_id:
            result.append(item)
    return result


def _post_to_connection(endpoint, connection_id, payload):
    client = boto3.client("apigatewaymanagementapi", endpoint_url=endpoint)
    try:
        client.post_to_connection(ConnectionId=connection_id, Data=json.dumps(payload).encode("utf-8"))
    except ClientError as e:
        # 410 Gone = client disconnected. Remove the stale connection.
        if e.response["Error"]["Code"] == "GoneException":
            CONNECTIONS.delete_item(Key={"connectionId": connection_id})
        else:
            print(f"post_to_connection failed for {connection_id}: {e}")


def _broadcast_queue(hospital_id, doctor_id, date):
    endpoint = os.environ.get("WS_ENDPOINT", "")
    if not endpoint:
        print("WS_ENDPOINT not set, skipping WebSocket push. Use GET /queue fallback.")
        return
    out = QUEUE.query(
        KeyConditionExpression="PK = :pk",
        ExpressionAttributeValues={":pk": f"{hospital_id}#{doctor_id}#{date}"},
    )
    waiting = sorted(
        [i for i in out.get("Items", []) if i.get("status") == "waiting"],
        key=lambda x: x.get("SK", ""),
    )
    payload = {
        "type": "queue_update",
        "hospitalId": hospital_id,
        "doctorId": doctor_id,
        "date": date,
        "queue": [{
            "token": item.get("token"),
            "patientName": item.get("patientName"),
            "position": i + 1,
            "waitingTimeMinutes": i * AVG_CONSULT_MIN,
        } for i, item in enumerate(waiting)],
    }
    for conn in _connections_for(hospital_id, doctor_id):
        _post_to_connection(endpoint, conn["connectionId"], payload)


def lambda_handler(event, context):
    # DynamoDB Streams event from the Queue table.
    if "Records" in event:
        for record in event["Records"]:
            image = record.get("dynamodb", {}).get("NewImage") or record.get("dynamodb", {}).get("OldImage")
            if not image:
                continue
            hospital_id = image.get("hospitalId", {}).get("S")
            doctor_id = image.get("doctorId", {}).get("S")
            date = image.get("date", {}).get("S")
            if hospital_id and doctor_id and date:
                _broadcast_queue(hospital_id, doctor_id, date)
        return {"statusCode": 200, "body": "Stream processed"}

    # WebSocket event from API Gateway V2.
    rc = event.get("requestContext", {})
    route_key = rc.get("routeKey", "")
    connection_id = rc.get("connectionId", "")
    if route_key == "$connect":
        q = event.get("queryStringParameters") or {}
        CONNECTIONS.put_item(Item={
            "connectionId": connection_id,
            "hospitalId": q.get("hospitalId", ""),
            "doctorId": q.get("doctorId", ""),
            "date": q.get("date", ""),
            "expiresAt": int(time.time()) + 3600,
        })
        return {"statusCode": 200, "body": "Connected"}
    if route_key == "$disconnect":
        if connection_id:
            CONNECTIONS.delete_item(Key={"connectionId": connection_id})
        return {"statusCode": 200, "body": "Disconnected"}
    # $default: client sent a message. Echo the current queue back.
    try:
        data = json.loads(event.get("body") or "{}")
        _broadcast_queue(data.get("hospitalId", ""), data.get("doctorId", ""), data.get("date", ""))
    except json.JSONDecodeError:
        pass
    return {"statusCode": 200, "body": "OK"}
