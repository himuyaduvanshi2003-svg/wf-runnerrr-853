# Automated Shorts Pipeline

Automated Google Drive to YouTube Shorts (`1080x1920`, `30fps`, H.264/AAC, `-14 LUFS`) rendering and upload workflow running on GitHub Actions.

## GitHub Actions Secrets

Add these 6 required encrypted secrets under **Settings -> Secrets and variables -> Actions**:

1. `YT_CLIENT_ID`
2. `YT_CLIENT_SECRET`
3. `YT_REFRESH_TOKEN`
4. `GDRIVE_QUEUE_FOLDER_ID`
5. `GDRIVE_DONE_FOLDER_ID`
6. `GDRIVE_FAILED_FOLDER_ID`

By default, Google Drive API v3 uses the same OAuth credentials (`YT_CLIENT_ID`, `YT_CLIENT_SECRET`, `YT_REFRESH_TOKEN` with the `https://www.googleapis.com/auth/drive` scope).

Optional fallback secret:

7. `GDRIVE_SERVICE_ACCOUNT_JSON` (only needed if you prefer service-account auth or your OAuth refresh token lacks Drive scope; if used, share the Queue, Done, and Failed Drive folders with the service account email with Editor access).

## Job `metadata.json` Schema

Place each pending job in its own subfolder inside the Queue folder containing `metadata.json`, `comp.html` (plus optional `assets/`, `events.json`, `job.json`), and a continuous master audio file (`mix_master.wav` or `mix_master.mp3`).

```json
{
  "title": "Sample title (max 100 chars)",
  "description": "Video description text.",
  "tags": ["tag1", "tag2"],
  "privacyStatus": "private",
  "engine": "hyperframes",
  "fps": 30,
  "duration": 30.0,
  "width": 1080,
  "height": 1920,
  "motionBlur": false,
  "shutterAngle": 180,
  "subframes": 1
}
```

### Field Notes

- `privacyStatus`: `"private"` (default if omitted), `"unlisted"`, or `"public"`.
- `width` / `height`: must be `1080` x `1920` to pass the strict Shorts QA gate.
- `fps`: defaults to `30`.
- `duration`: optional override in seconds; if omitted, probed from the master audio track.
- `motionBlur`: set to `true` (or `subframes > 1`) to enable 180-degree shutter subframe motion blur blending.

## Trigger a Test Run

1. Upload one job subfolder into the Queue folder on Google Drive.
2. Open the **Actions** tab in this repository.
3. Select **Shorts Pipeline** from the workflow list.
4. Click **Run workflow**, optionally set the worker count (`1`–`8`, default `4`), and submit.
5. Check the workflow logs for generic status checkpoints (`job_found`, `render_complete`, `qa_passed`, `upload_complete`) and verify the job folder moved to the Done folder with `receipt.json`.
