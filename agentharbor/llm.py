"""Small, non-streaming Chat Completions client shared by actors and judges."""

import http.client
import ipaddress
import json
import urllib.error
import urllib.parse
import urllib.request

MAX_RESPONSE = 4 * 1024 * 1024


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    # Do not forward authorization or task data to a redirected endpoint.
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _endpoint(base: str) -> tuple[str, bool]:
    try:
        url = urllib.parse.urlsplit(base)
        host = url.hostname or ""
        _ = url.port  # Also check the syntax and range of explicit ports.
    except ValueError:
        raise RuntimeError("Invalid model endpoint") from None
    if (not host or url.username is not None or url.query or url.fragment
            or any(ord(c) <= 32 or c == "\\" for c in base)):
        raise RuntimeError("Use a model base URL without credentials, queries or fragments")
    try:
        local = ipaddress.ip_address(host).is_loopback
    except ValueError:
        local = host.lower() == "localhost"
    if url.scheme != "https" and not (local and url.scheme == "http"):
        raise RuntimeError("Model endpoint requires HTTPS except on loopback")
    endpoint = base.rstrip("/")
    if not endpoint.endswith("/chat/completions"):
        endpoint += "/chat/completions"
    return endpoint, local


def chat(*, model: str, messages: list, settings: dict, tools: list | None = None) -> dict:
    """Return the original API object. Authorization is never part of the payload."""
    endpoint, local = _endpoint(str(settings.get("base_url", "")))
    key = (settings.get("api_key") or "").strip()
    if not local and not key:
        raise RuntimeError("Set AGENTHARBOR_API_KEY for a remote provider")
    if not model or not messages:
        raise ValueError("A model and a nonempty conversation are required")
    body = {"model": model, "messages": messages, "stream": False}
    if tools:
        body.update(tools=tools, tool_choice="auto")
    if "temperature" in settings:
        body["temperature"] = float(settings["temperature"])
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    # Bypass environment proxies for local inference and self-tests.
    handlers = [_NoRedirect()]
    if local:
        handlers.append(urllib.request.ProxyHandler({}))
    try:
        payload = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
        request = urllib.request.Request(endpoint, payload, headers)
        opener = urllib.request.build_opener(*handlers)
        with opener.open(request, timeout=float(settings.get("timeout", 60))) as response:
            data = response.read(MAX_RESPONSE + 1)
        if len(data) > MAX_RESPONSE:
            raise RuntimeError("Model response exceeds the 4 MiB limit")
        result = json.loads(data)
    except urllib.error.HTTPError as exc:
        exc.close()
        raise RuntimeError(f"Model API returned HTTP {exc.code}") from None
    except (OSError, http.client.HTTPException, ValueError, RecursionError):
        # Never include transport exceptions or response bodies in a public trace.
        raise RuntimeError("Model request failed or response was not valid JSON") from None
    if not isinstance(result, dict) or result.get("error"):
        raise RuntimeError("Model API did not return a completion")
    if len(key) >= 8 and key in json.dumps(result, ensure_ascii=False):
        raise RuntimeError("Refusing model response containing a credential")
    return result
