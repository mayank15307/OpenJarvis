#!/usr/bin/env python3
"""JARVIS Gemini proxy with password-protected, signed browser sessions."""
import hashlib
import hmac
import json
import os
import time
import urllib.error
import urllib.request
from http.cookies import SimpleCookie, CookieError
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

MODEL = "gemini-3.8-flash"
API_URL = "https://generativelanguage.googleapis.com/v1beta/models/" + MODEL + ":generateContent"
MAX_BODY = 16384
SESSION_TTL = 12 * 60 * 60
COOKIE_NAME = "jarvis_session"
SYSTEM_INSTRUCTION = (
    "You are JARVIS, a helpful personal assistant. Be clear, practical, and honest "
    "about uncertainty. Keep responses age-appropriate. Do not provide instructions "
    "for dangerous activities, weapons, drugs, self-harm, or evading safety rules. "
    "You are currently chat-only: you cannot access files, accounts, devices, or "
    "perform actions. Never claim to have performed an external action."
)

def session_secret():
    password = os.environ.get("JARVIS_ACCESS_PASSWORD", "")
    if not password:
        return b""
    configured = os.environ.get("JARVIS_SESSION_SECRET", password)
    return hashlib.sha256(configured.encode("utf-8")).digest()

def make_session():
    issued = str(int(time.time()))
    nonce = os.urandom(16).hex()
    payload = issued + "." + nonce
    signature = hmac.new(session_secret(), payload.encode("ascii"), hashlib.sha256).hexdigest()
    return payload + "." + signature

def valid_session(cookie_header):
    secret = session_secret()
    if not secret:
        return False
    try:
        cookies = SimpleCookie()
        cookies.load(cookie_header or "")
        value = cookies[COOKIE_NAME].value
        issued, nonce, signature = value.split(".", 2)
        age = int(time.time()) - int(issued)
        if age < 0 or age > SESSION_TTL or len(nonce) != 32:
            return False
        payload = issued + "." + nonce
        expected = hmac.new(secret, payload.encode("ascii"), hashlib.sha256).hexdigest()
        return hmac.compare_digest(signature, expected)
    except (KeyError, ValueError, TypeError, CookieError):
        return False

class Handler(SimpleHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/api/health":
            self.send_json(200, {
                "status": "ok",
                "model": MODEL,
                "gemini_key_configured": bool(os.environ.get("GEMINI_API_KEY")),
                "access_configured": bool(os.environ.get("JARVIS_ACCESS_PASSWORD")),
                "authenticated": valid_session(self.headers.get("Cookie", "")),
            })
            return
        super().do_GET()

    def do_POST(self):
        if self.path == "/api/session":
            self.create_session()
            return
        if self.path == "/api/logout":
            self.send_response(200)
            self.send_header("Set-Cookie", COOKIE_NAME + "=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0" + self.secure_cookie_flag())
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if self.path != "/api/chat":
            self.send_json(404, {"error": "Not found"})
            return
        if not valid_session(self.headers.get("Cookie", "")):
            self.send_json(401, {"error": "Please unlock JARVIS before sending messages."})
            return
        key = os.environ.get("GEMINI_API_KEY")
        if not key:
            self.send_json(503, {"error": "The Gemini key is not available to the server. Check the server secret."})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length < 1 or length > MAX_BODY:
                self.send_json(413, {"error": "Message is too large. Please shorten it."})
                return
            payload = json.loads(self.rfile.read(length))
            messages = payload.get("messages", [])
            if not isinstance(messages, list) or not messages or len(messages) > 12:
                self.send_json(400, {"error": "Send between 1 and 12 recent messages."})
                return
            contents = []
            for item in messages:
                if not isinstance(item, dict) or item.get("role") not in ("user", "model"):
                    continue
                value = item.get("text", "")
                if not isinstance(value, str) or not value.strip() or len(value) > 2000:
                    continue
                contents.append({"role": item["role"], "parts": [{"text": value}]})
            if not contents or contents[-1]["role"] != "user":
                self.send_json(400, {"error": "Please enter a message first."})
                return
            request_data = {
                "systemInstruction": {"parts": [{"text": SYSTEM_INSTRUCTION}]},
                "contents": contents,
                "generationConfig": {"temperature": 0.7, "maxOutputTokens": 700}
            }
            req = urllib.request.Request(
                API_URL,
                data=json.dumps(request_data).encode("utf-8"),
                headers={"Content-Type": "application/json", "x-goog-api-key": key},
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=45) as response:
                    result = json.loads(response.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                detail = ""
                try:
                    error_data = json.loads(exc.read().decode("utf-8"))
                    detail = error_data.get("error", {}).get("message", "")
                except (ValueError, UnicodeDecodeError, AttributeError):
                    pass
                if exc.code == 429:
                    message = "Gemini free-tier rate limit reached. Wait before trying again."
                elif exc.code in (401, 403):
                    message = "Gemini rejected the API key or API access. Check the key and API access settings."
                elif exc.code == 404:
                    message = "Gemini model or endpoint was not found. Check the configured model name."
                else:
                    message = "Gemini API returned HTTP " + str(exc.code) + "."
                if detail:
                    message += " Details: " + detail[:500]
                self.send_json(502, {"error": message})
                return
            except urllib.error.URLError as exc:
                reason = getattr(exc, "reason", None)
                if isinstance(reason, TimeoutError):
                    self.send_json(504, {"error": "The connection to Gemini timed out. Please try again."})
                else:
                    self.send_json(502, {"error": "JARVIS could not connect to Gemini. Check the server internet connection and try again."})
                return
            except TimeoutError:
                self.send_json(504, {"error": "The connection to Gemini timed out. Please try again."})
                return
            candidates = result.get("candidates", [])
            parts = candidates[0].get("content", {}).get("parts", []) if candidates else []
            answer = "\\n".join(p.get("text", "") for p in parts if isinstance(p, dict))
            if not answer:
                self.send_json(502, {"error": "Gemini returned no text. Please try another question."})
                return
            self.send_json(200, {"reply": answer})
        except (ValueError, json.JSONDecodeError):
            self.send_json(400, {"error": "I couldn't read that request. Please try again."})
        except Exception as exc:
            print("JARVIS server error:", type(exc).__name__, str(exc))
            self.send_json(500, {"error": "JARVIS encountered an unexpected server error. Check the server terminal for the diagnostic message."})

    def create_session(self):
        expected = os.environ.get("JARVIS_ACCESS_PASSWORD", "")
        if not expected:
            self.send_json(503, {"error": "JARVIS access is not configured. Set JARVIS_ACCESS_PASSWORD on the server."})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length < 1 or length > 4096:
                self.send_json(400, {"error": "Enter your access password."})
                return
            payload = json.loads(self.rfile.read(length))
            supplied = payload.get("password", "") if isinstance(payload, dict) else ""
            if not isinstance(supplied, str) or not hmac.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8")):
                self.send_json(401, {"error": "That access password is incorrect."})
                return
            self.send_response(200)
            self.send_header("Set-Cookie", COOKIE_NAME + "=" + make_session() + "; HttpOnly; SameSite=Strict; Path=/; Max-Age=" + str(SESSION_TTL) + self.secure_cookie_flag())
            self.send_header("Cache-Control", "no-store")
            body = json.dumps({"authenticated": True, "expires_in": SESSION_TTL}).encode("utf-8")
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (ValueError, json.JSONDecodeError):
            self.send_json(400, {"error": "I couldn't read that login request."})

    def secure_cookie_flag(self):
        return "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" or self.server.server_port == 443 else ""

    def send_json(self, status, data):
        body = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

if __name__ == "__main__":
    server = ThreadingHTTPServer(("0.0.0.0", 8000), lambda *a, **kw: Handler(*a, directory="jarvis", **kw))
    print("JARVIS server ready on port 8000 using " + MODEL)
    if not os.environ.get("JARVIS_ACCESS_PASSWORD"):
        print("WARNING: Set JARVIS_ACCESS_PASSWORD before exposing this server publicly.")
    server.serve_forever()
