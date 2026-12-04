#!/usr/bin/env python3
"""Seed demo data for the Tele-Consultation MVP.

Karnataka hospitals ONLY. All names are DEMO data - the doctors are
labelled (Demo) and are not real people. Run AFTER `sam deploy`:
    pip install -r requirements.txt
    python seed.py
    python seed.py --date 2026-12-04

Tables are created by SAM. This script only puts items into them.
Region: ap-south-1 (Mumbai) only.
"""
import argparse
import datetime
import os
import sys

import boto3

HOSPITALS = [
    {"hospitalId": "H1", "name": "Chigateri District Hospital, Davanagere"},
    {"hospitalId": "H2", "name": "Bapuji Hospital, Davanagere"},
    {"hospitalId": "H3", "name": "SSIMS, Davanagere"},
    {"hospitalId": "H4", "name": "Arogya Central Hospital, Bengaluru"},
    {"hospitalId": "H5", "name": "Mysuru Heritage Health Hospital, Mysuru"},
]

DOCTORS = [
    {"doctorId": "dr-ananya", "name": "Dr. Ananya (Demo)", "dept": "General Medicine", "avgMin": 10},
    {"doctorId": "dr-ravi", "name": "Dr. Ravi (Demo)", "dept": "Paediatrics", "avgMin": 10},
]

# Morning 11:00-12:45, evening 17:30-18:45, 10 minutes each.
SLOT_TIMES = [
    "11:00", "11:10", "11:20", "11:30", "11:40", "11:50",
    "12:00", "12:10", "12:20", "12:30", "12:40",
    "17:30", "17:40", "17:50", "18:00", "18:10", "18:20", "18:30", "18:40",
]

# 3-5 demo patients in queue per doctor, for the first doctor only,
# so the live queue demo has something to show.
DEMO_PATIENTS = ["Demo Patient 1", "Demo Patient 2", "Demo Patient 3", "Demo Patient 4"]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--stack", default="tele-consultation-mvp")
    parser.add_argument("--date", default=datetime.date.today().isoformat())
    parser.add_argument("--region", default="ap-south-1")
    args = parser.parse_args()
    date = args.date
    dynamodb = boto3.resource("dynamodb", region_name=args.region)
    slots = dynamodb.Table(os.environ.get("SLOTS_TABLE", f"{args.stack}-Slots"))
    appointments = dynamodb.Table(os.environ.get("APPOINTMENTS_TABLE", f"{args.stack}-Appointments"))
    queue = dynamodb.Table(os.environ.get("QUEUE_TABLE", f"{args.stack}-Queue"))

    count_slots = 0
    for hospital in HOSPITALS:
        for doctor in DOCTORS:
            pk = f"{hospital['hospitalId']}#{doctor['doctorId']}#{date}"
            for t in SLOT_TIMES:
                slots.put_item(Item={
                    "PK": pk, "SK": t,
                    "hospitalId": hospital["hospitalId"],
                    "doctorId": doctor["doctorId"],
                    "date": date, "time": t, "status": "free",
                })
                count_slots += 1

    # Book the first 4 morning slots for the first doctor of H1, H2, H3
    # so the queue is live in the demo. Use the same transaction logic
    # as the API: slot -> booked, appointment + queue entry.
    count_queue = 0
    for hospital in HOSPITALS[:3]:
        doctor = DOCTORS[0]
        pk = f"{hospital['hospitalId']}#{doctor['doctorId']}#{date}"
        for i, patient in enumerate(DEMO_PATIENTS):
            t = SLOT_TIMES[i]
            appointment_id = f"demo-{hospital['hospitalId']}-{i+1}"
            token = f"{i+1:03d}"
            slots.update_item(Key={"PK": pk, "SK": t},
                              UpdateExpression="SET #s = :b, appointmentId = :a",
                              ExpressionAttributeNames={"#s": "status"},
                              ExpressionAttributeValues={":b": "booked", ":a": appointment_id})
            appointments.put_item(Item={
                "appointmentId": appointment_id,
                "hospitalId": hospital["hospitalId"], "doctorId": doctor["doctorId"],
                "patientId": f"demo-patient-{i+1}", "patientName": patient,
                "date": date, "time": t, "status": "booked", "token": token,
            })
            queue.put_item(Item={
                "PK": pk, "SK": token,
                "hospitalId": hospital["hospitalId"], "doctorId": doctor["doctorId"],
                "date": date, "token": token, "appointmentId": appointment_id,
                "patientId": f"demo-patient-{i+1}", "patientName": patient,
                "status": "waiting", "version": 1,
            })
            count_queue += 1
    print(f"Seeded {count_slots} slots for {date}.")
    print(f"Seeded {count_queue} demo queue patients (4 each in H1, H2, H3).")
    print("Hospitals: " + ", ".join(h["name"] for h in HOSPITALS))
    print("Waiting time = patients ahead x 10 minutes.")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(f"Seed failed: {e}", file=sys.stderr)
        print("Check: tables exist (sam deploy done?), region is ap-south-1, aws configure is done.", file=sys.stderr)
        sys.exit(1)
