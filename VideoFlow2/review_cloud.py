"""Opt-in cloud review. Calls can incur provider charges; no automatic calls or retries."""
import base64
import json
import os
import re
import urllib.error
import urllib.request
import conversations

_TIMEOUT = 30
_MAX_REQUEST = 12 * 1024 * 1024
_MAX_RESPONSE = 2 * 1024 * 1024


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def call(provider: str, prompt: str, images: list[bytes], *, confirmed: bool = False,
         gemini_key: str = '', gemini_model: str = '') -> dict:
    """Send the supplied content only after explicit confirmation.

    The caller must establish provider-side free quota or billing controls before
    confirming. API requests themselves cannot guarantee zero cost.
    """
    if confirmed is not True:
        raise PermissionError("Cloud transmission requires explicit confirmation.")
    if provider not in ("deepseek", "gemini"):
        raise ValueError("Unsupported provider.")
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("A nonempty text prompt is required.")
    if not isinstance(images, list) or len(images) > 6:
        raise ValueError("At most six JPEG frames are allowed.")
    if provider == "deepseek" and images:
        raise ValueError("DeepSeek accepts text only.")
    if any(not isinstance(i, bytes) or not i.startswith(b"\xff\xd8\xff") for i in images):
        raise ValueError("Frames must be JPEG bytes.")
    if len(prompt.encode("utf-8")) + sum(map(len, images)) > _MAX_REQUEST:
        raise ValueError("Request exceeds size limit.")
    key_name = "DEEPSEEK_API_KEY" if provider == "deepseek" else "GEMINI_API_KEY"
    key = os.environ.get(key_name, "").strip()
    if provider == "gemini":
        key = gemini_key.strip() or key or os.environ.get("GOOGLE_API_KEY","").strip()
    if not key or not re.fullmatch(r"[A-Za-z0-9_.-]+", key):
        raise ValueError(f"Missing or invalid {key_name}.")
    headers = {"Content-Type": "application/json"}
    if provider == "deepseek":
        url = "https://api.deepseek.com/chat/completions"
        headers["Authorization"] = "Bearer " + key
        body = {
            "model": "deepseek-flash",
            "messages": [
                {"role": "system", "content": "Return a JSON object."},
                {"role": "user", "content": prompt},
            ],
            "response_format": {"type": "json_object"},
            "max_tokens": 2048,
        }
    else:
        model = gemini_model.strip() or os.environ.get("FLOW_GEMINI_MODEL", "").strip()
        if not re.fullmatch(r"gemini-[a-zA-Z0-9][a-zA-Z0-9.-]*", model):
            raise ValueError("Missing or invalid FLOW_GEMINI_MODEL.")
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        headers["x-goog-api-key"] = key
        parts = [{"text": prompt}]
        parts.extend({"inlineData": {"mimeType": "image/jpeg", "data": base64.b64encode(i).decode("ascii")}} for i in images)
        body = {
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"responseMimeType": "application/json", "maxOutputTokens": 2048},
        }
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    if len(data) > _MAX_REQUEST:
        raise ValueError("Request exceeds size limit.")
    request = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.build_opener(_NoRedirect()).open(request, timeout=_TIMEOUT) as response:
            raw = response.read(_MAX_RESPONSE + 1)
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Cloud API returned HTTP {exc.code}.") from None
    except (OSError, ValueError, urllib.error.URLError):
        raise RuntimeError("Cloud API connection failed.") from None
    if len(raw) > _MAX_RESPONSE:
        raise RuntimeError("Cloud API response exceeds size limit.")
    try:
        result = json.loads(raw)
        if provider == "deepseek":
            content = result["choices"][0]["message"]["content"]
        else:
            parts = result["candidates"][0]["content"]["parts"]
            content = "".join(p["text"] for p in parts if "text" in p and not p.get("thought"))
        if isinstance(content,str) and content.strip():
            conversations.remember("DeepSeek" if provider=="deepseek" else "Gemini","API",
                                   body["model"] if provider=="deepseek" else model,prompt,content,pictures=images)
        output = json.loads(content)
        if not isinstance(output, dict):
            raise ValueError
        return output
    except (ValueError, TypeError, KeyError, IndexError):
        raise RuntimeError("Cloud API did not return a JSON object.") from None
