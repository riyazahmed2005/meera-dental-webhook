# Meera Dental Clinic – Sarvam Webhook Backend

A small FastAPI service that receives Sarvam Voice Agents inbound call-completion events, verifies signed deliveries, and stores call records in SQLite.

## 1. What it stores

- Caller phone number and agent phone number
- Call ID (`interaction_id`), agent/deployment IDs and duration
- Call disposition from agent variables
- Selected appointment fields from agent variables
- Full interaction transcript
- Original JSON payload

The database uses `interaction_id` as a unique key, so a retried delivery updates the same record instead of creating duplicates.

## 2. Run locally (Windows PowerShell)

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

Edit `.env` and set:
- `SARVAM_SIGNING_SECRET`: the signing secret Sarvam shows once when you create a saved webhook.
- `ADMIN_TOKEN`: a long private token for reading stored calls.

Load the environment variables into your PowerShell session (replace the values):

```powershell
$env:APP_ENV="development"
$env:SARVAM_SIGNING_SECRET="whsec_PASTE_YOUR_SECRET"
$env:ADMIN_TOKEN="use-a-long-random-private-token"
$env:DATABASE_PATH="calls.db"
uvicorn main:app --reload
```

Open:
- Health check: http://127.0.0.1:8000/health
- API docs: http://127.0.0.1:8000/docs

A local URL is not reachable by Sarvam. Deploy the app to get an HTTPS URL.

## 3. Deploy to Render

1. Create a GitHub repository and upload these project files.
2. In Render, choose **New → Blueprint** and connect the repository containing `render.yaml`.
3. Render creates the web service and a 1 GB persistent disk.
4. In the service's Environment settings, set `SARVAM_SIGNING_SECRET` to the secret copied from Sarvam.
5. Deploy. Your endpoint will be:

   `https://YOUR-RENDER-SERVICE.onrender.com/webhooks/sarvam`

6. Test `https://YOUR-RENDER-SERVICE.onrender.com/health`.

The persistent disk is important: SQLite data stored on an ephemeral filesystem can be lost when a service restarts or redeploys. Confirm Render's current disk pricing and availability before creating the service.

## 4. Configure Sarvam

Use a **saved webhook config** rather than an unsigned one-off URL:

1. In Sarvam Voice Agents, open **Settings → Webhooks**.
2. Click **Add webhook**.
3. Name: `Meera Call Records`
4. Callback URL: `https://YOUR-RENDER-SERVICE.onrender.com/webhooks/sarvam`
5. Create it and copy the signing secret immediately. Sarvam shows it only once.
6. Put that secret in Render as `SARVAM_SIGNING_SECRET`.
7. Select this saved webhook in the inbound deployment's webhook configuration.

Do not paste the signing secret into chat, GitHub, or source code.

## 5. Agent variables to configure in Sarvam

For appointment extraction, configure agent output variables with stable names such as:

- `customer_name`
- `appointment_date`
- `appointment_time`
- `appointment_status`
- `reason_for_visit`
- `call_disposition`
- `follow_up_required`

The backend reads these from `final_agent_variables` and `output_agent_variables`. The actual variable names must match the ones configured in your Sarvam agent.

## 6. Read stored calls

```powershell
curl.exe -H "Authorization: Bearer YOUR_ADMIN_TOKEN" "https://YOUR-RENDER-SERVICE.onrender.com/admin/calls"
```

Protect this endpoint and its token. Call records contain personal information and transcripts; restrict access and apply an appropriate retention policy.

## 7. Important notes

- This endpoint accepts **signed** Sarvam webhook deliveries only.
- It verifies the signature against the raw request body and rejects timestamps older than five minutes.
- Sarvam's inbound deployment payload uses `interaction_id`, `user_phone_number`, `agent_phone_number`, `duration`, `final_agent_variables`, `output_agent_variables`, and `interaction_transcript`.
- A successful HTTP response means the record was saved.
- This is a starter backend. Before handling real patient calls, add access controls, monitoring, backups, a retention/deletion process, and appropriate privacy/security review.
