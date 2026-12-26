# SnapDeals

Scan any product photo, camera frame, or store URL to compare real-time Indian e-commerce prices, store coupons, and bank offers ranked lowest-first.

## Local Setup

```bash
pip install -r requirements.txt
cp .env.example .env  # Add GEMINI_API_KEY
uvicorn main:app --reload --port 8001
```

## Deploy on Render

1. Push this repository to GitHub (make sure `.env` is never committed — it is in `.gitignore`).
2. In Render Dashboard, click **New + -> Blueprint** (uses `render.yaml`) or **New + -> Web Service**.
3. Set Build Command: `pip install -r requirements.txt` and Start Command: `uvicorn main:app --host 0.0.0.0 --port $PORT`.
4. Under **Environment Variables**, add `GEMINI_API_KEY` (and optional `SERPAPI_API_KEY` / `SERPER_API_KEY` / `CLOUD_VISION_API_KEY`).
