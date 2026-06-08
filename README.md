# WestForge AI API

Self-hosted AI API powered by Ollama and Qwen, with a premium admin dashboard for WestForge AI.

## Features

* FastAPI backend
* Ollama integration
* Qwen 2.5 support
* API key management
* Usage limits
* Premium admin dashboard
* Analytics and system health
* PM2 deployment
* Self-hosted infrastructure

## Installation

```bash
pip install -r requirements.txt
python -m uvicorn main:app --host 0.0.0.0 --port 8000
```

## Admin Dashboard

Open `http://localhost:8000/admin` to access the WestForge AI control plane.

The dashboard expects the `ADMIN_KEY` environment variable. It stores the key locally in the browser so you only need to enter it once per session.

## API

### Chat

POST `/ai/chat`

Headers:

```text
x-api-key: YOUR_API_KEY
```

Body:

```json
{
  "message": "Hello"
}
```
