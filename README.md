# Tele-Consultation Scheduling and Virtual Queue Platform
## Team Cloud — CLOUDNEX Round 2 MVP

Book online, get a token, see your live place in queue from home,
join video consult at your turn.

**Waiting time = patients ahead × 10 minutes**
Recalculated on Next, cancel and reschedule.

**Region: ap-south-1 (Mumbai) only. All writes go to Mumbai.**

---

## What this MVP builds (working)

- Patient page: pick hospital / doctor / date, see free slots, book, live queue, cancel, reschedule
- Doctor page: today's queue live, NEXT button (atomic), demo video link
- Book with DynamoDB conditional write / transaction — no double booking
- Live queue + waiting time by WebSocket (DynamoDB Streams → Lambda → WebSocket), with GET /queue polling every 10 s as fallback
- Cancel frees the slot at once. Reschedule uses a transaction.
- DynamoDB On-Demand tables: Slots, Appointments, Queue, Connections
- Karnataka demo seed data (see `seed.py`)

## What is NOT deployed (designed only — say this honestly to judges)

- Real Amazon Chime SDK video — `consult-fn` returns a **demo video link only**
- Multi-region Singapore failover — Mumbai only in this deploy
- Full Admin panel — Admin role exists in the design, not as a full UI here
- Real SMS / SES email / EventBridge reminders — `notify-fn` logs only (demo)
- CloudFront distribution — frontend is hosted on S3 in this MVP; add CloudFront if time allows

---

## 1) Install (once, on your laptop)

- Python 3.12 — check: `python3 --version`
- Node.js LTS — check: `node -v` (needed by SAM, not by the Python code)
- AWS CLI — https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html — check: `aws --version`
- SAM CLI — https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/install-sam-cli.html — check: `sam --version`
- Git, VS Code (main editor). Antigravity / OpenCode can open the same folder.

## 2) Connect AWS

```bash
aws configure
# AWS Access Key ID:     <your key>
# AWS Secret Access Key: <your secret>
# Default region name:   ap-south-1
# Default output format: json
aws sts get-caller-identity
```

Use your own AWS account. Do not paste keys into code or chat.

## 3) Build

```bash
cd tele-consultation-mvp
sam build
```

## 4) Deploy (first time)

```bash
./deploy.sh --guided
# Answer: stack name tele-consultation-mvp, region ap-south-1,
# confirm changeset, allow SAM to create IAM roles (CAPABILITY_IAM).
# After the first deploy, just run:
./deploy.sh
```

Copy the Outputs from the deploy:
- `HttpApiUrl` → `frontend/config.js` as `API_URL`
- `WebSocketUrl` → `frontend/config.js` as `WS_URL`

## 5) Seed Karnataka demo data

```bash
pip install -r requirements.txt
python seed.py
# Optional, for a fixed date: python seed.py --date 2026-12-04
```

Seeded: Chigateri District Hospital (Davanagere), Bapuji Hospital
(Davanagere), SSIMS (Davanagere), Arogya Central Hospital (Bengaluru),
Mysuru Heritage Health Hospital (Mysuru). 2 demo doctors per hospital,
slots 11:00–12:45 and 17:30–18:45, 10 min each, 4 demo patients in
queue for the first doctor of H1, H2 and H3.

## 6) Upload the frontend

```bash
BUCKET=<FrontendBucketName from sam outputs> ./deploy-frontend.sh
# Or open frontend/index.html locally and set config.js first.
# Patient page: frontend/index.html
# Doctor page:  frontend/doctor.html
```

## 7) Test with curl (replace API_URL)

```bash
API_URL="https://<api-id>.execute-api.ap-south-1.amazonaws.com"

# Free slots
curl "$API_URL/slots?hospitalId=H1&doctorId=dr-ananya&date=2026-12-04"

# Book a slot (change time to a free slot)
curl -X POST "$API_URL/appointments" -H "Content-Type: application/json" \
  -d '{"hospitalId":"H1","doctorId":"dr-ananya","date":"2026-12-04","time":"11:10","patientId":"demo-patient-9","patientName":"Demo Patient 9"}'

# Live queue
curl "$API_URL/queue?hospitalId=H1&doctorId=dr-ananya&date=2026-12-04"

# Doctor clicks NEXT
curl -X POST "$API_URL/queue/next" -H "Content-Type: application/json" \
  -d '{"hospitalId":"H1","doctorId":"dr-ananya","date":"2026-12-04"}'

# Cancel (use the appointmentId returned by book)
curl -X PUT "$API_URL/appointments/<appointmentId>/cancel" -H "Content-Type: application/json" -d '{}'

# Reschedule
curl -X PUT "$API_URL/appointments/<appointmentId>/reschedule" -H "Content-Type: application/json" \
  -d '{"date":"2026-12-04","time":"12:00"}'
```

Book the same slot twice — the second call must return **409 Slot already booked**.

## 8) Demo script (3 minutes)

1. 0:00–0:30 — Problem: 2–3 hour wait for a 10 min consult, double booking.
2. 0:30–2:00 — Live demo: book a slot, show token + waiting time, book the same slot again (409), doctor clicks NEXT, queue moves up live.
3. 2:00–2:30 — Architecture: S3 + API Gateway + Lambda + DynamoDB, WebSocket live push, writes Mumbai only.
4. 2:30–3:00 — Impact: before 2 hours waiting, after 10 min live wait; what is MVP vs designed-only (say it plainly).

## 9) Common errors and fixes

| Error | Fix |
|---|---|
| `sam: command not found` | Install SAM CLI, restart terminal |
| `aws: command not found` / `Unable to locate credentials` | Install AWS CLI, run `aws configure`, region `ap-south-1` |
| CORS error in browser | API is HttpApi with `*` CORS in template.yaml. Redeploy after changing it. Do not disable CORS in the browser. |
| 502 Bad Gateway | Lambda crashed. Check CloudWatch Logs for that function. Check the return shape is `{statusCode, headers, body: json.dumps(...)}`. |
| 504 / timeout | Lambda timeout is 10 s in template.yaml (never leave the 3 s default). API Gateway hard limit is 29 s. |
| 409 Slot already booked | This is correct behaviour, not a bug. Pick another free slot. |
| 404 Route not found | Check the path and method match template.yaml exactly, and API_URL has no trailing `/`. |
| `TransactionCanceledException` on book | Slot was taken between load and book. Show the user the free slots again. |
| WebSocket does not connect | Check WS_URL in config.js (starts `wss://`, ends `/Prod`). The page still works — GET /queue polling every 10 s is the fallback. |
| `AccessDenied` / IAM | The function needs DynamoDBCrudPolicy on its table (already in template.yaml). Redeploy, do not add keys in code. |
| Wrong region | Everything is `ap-south-1`. Check `samconfig.toml`, `aws configure`, and the API URL. |
| `sam deploy` asks for a bucket | Run `./deploy.sh --guided` the first time, then `./deploy.sh`. |

## 10) Open in VS Code / Antigravity / OpenCode

- VS Code: File → Open Folder → `tele-consultation-mvp`
- Antigravity / OpenCode: open the same folder. Edit `frontend/config.js` first, then run the steps in sections 3–6 in the built-in terminal.
- Keep one person as the deployer. Others edit code and commit small changes. Do not edit the same file at the same time.

## File list

```
template.yaml
samconfig.toml
requirements.txt
seed.py
deploy.sh
deploy-frontend.sh
README.md
src/scheduling/app.py   # POST /appointments, GET /slots, GET /queue, PUT cancel/reschedule
src/queue/app.py        # POST /queue/next (atomic), POST /queue/join
src/realtime/app.py     # WebSocket $connect/$disconnect, DynamoDB Streams push
src/consult/app.py      # POST /video/join - demo link only
src/notify/app.py       # POST /notify - demo log only
frontend/config.js      # API_URL + WS_URL - fill after deploy
frontend/app.js         # fetch() with res.ok, WebSocket + polling fallback
frontend/index.html     # Patient page
frontend/doctor.html    # Doctor page
```
