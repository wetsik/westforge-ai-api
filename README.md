# WestForge AI API

Self-hosted AI API powered by Ollama and Qwen.

## Features

* FastAPI backend
* Ollama integration
* Qwen 2.5 support
* API key management
* Usage limits
* PM2 deployment
* Self-hosted infrastructure

## Installation

```bash
pip install -r requirements.txt
python -m uvicorn main:app --host 0.0.0.0 --port 8000
```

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
