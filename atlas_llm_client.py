"""Strict loopback-only Ollama HTTP transport for ATLAS Local-AI.

Sole product module permitted to perform local LLM inference HTTP calls.
Enforces:
- Loopback-only host/IP allowlist (127.0.0.1, localhost, ::1) by default.
- Explicit ATLAS_ALLOW_INTERNAL_ENDPOINT=1 opt-in for RFC1918 / IPv6 ULA only.
- Resolved-IP pinning (prevents DNS rebinding), proxy bypass, redirect rejection.
- Cloud/remote-backed model rejection before transmitting corpus text.
- Dual model-identity capture (/api/tags SHA-256 digest + /api/show canonical hash)
  with post-inference digest mutation detection.
"""

from __future__ import annotations

import hashlib
import http.client
import ipaddress
import json
import math
import os
import re
import socket
import ssl
import time
from typing import Any, Dict, List, Mapping, Optional, Tuple
from urllib.parse import urlsplit

from atlas_ai_types import Completion, Endpoint, ModelIdentity

DEFAULT_OLLAMA_ENDPOINT = "http://127.0.0.1:11434"
INTERNAL_OPT_IN_ENV = "ATLAS_ALLOW_INTERNAL_ENDPOINT"
ALLOWED_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
ALLOWED_ROUTES = frozenset({("GET", "/api/tags"), ("GET", "/api/version"), ("POST", "/api/show"), ("POST", "/api/chat")})

_RFC1918_NETS = (
    ipaddress.IPv4Network("10.0.0.0/8"),
    ipaddress.IPv4Network("172.16.0.0/12"),
    ipaddress.IPv4Network("192.168.0.0/16"),
)
_ULA_NET = ipaddress.IPv6Network("fc00::/7")
_CGNAT_NET = ipaddress.IPv4Network("100.64.0.0/10")
_SHA256_RE = re.compile(r"^(?:sha256:)?([0-9a-f]{64})$", re.IGNORECASE)
_CLOUD_KEY_NAMES = frozenset({"remote_host", "remote_model", "cloud_host", "cloud_endpoint"})
_NUMERIC_LIKE_LABEL_RE = re.compile(r"^(?:0[xX][0-9a-fA-F]+|[0-9]+)$")


class LLMTransportError(RuntimeError):
    """Raised when an endpoint, transport, or response violates ATLAS Local-AI contracts."""


class EndpointPolicyError(LLMTransportError):
    """Raised when a URL or resolved IP address is disallowed by loopback/internal policy."""


class CloudModelRejectedError(LLMTransportError):
    """Raised when model metadata indicates a cloud/remote-backed model."""


class ModelMutationError(LLMTransportError):
    """Raised when a model digest changes between inspection and post-inference verification."""


def _unwrap_ip(raw_ip: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    ip = ipaddress.ip_address(raw_ip)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def _is_ip_allowed(raw_ip: str, *, allow_internal: bool) -> Tuple[bool, bool]:
    """Return (allowed, is_loopback) for a resolved IP address."""
    try:
        ip = _unwrap_ip(raw_ip)
    except ValueError:
        return False, False

    if ip.is_loopback:
        return True, True
    if not allow_internal:
        return False, False

    if ip.is_unspecified or ip.is_link_local or ip.is_multicast or ip.is_reserved:
        return False, False

    if isinstance(ip, ipaddress.IPv4Address):
        if ip in _CGNAT_NET:
            return False, False
        if any(ip in net for net in _RFC1918_NETS):
            return True, False
        return False, False

    if isinstance(ip, ipaddress.IPv6Address):
        if ip in _ULA_NET:
            return True, False
        return False, False

    return False, False


def _validate_host_syntax(host: str, raw_netloc: str, *, allow_internal: bool) -> str:
    if not host:
        raise EndpointPolicyError("Endpoint URL must include a host.")
    if "%" in raw_netloc or "%" in host:
        raise EndpointPolicyError("Percent-encoded or scoped IPv6 hosts are forbidden.")
    try:
        raw_netloc.encode("ascii")
        host.encode("ascii")
    except UnicodeEncodeError as exc:
        raise EndpointPolicyError("Non-ASCII endpoint hosts are forbidden.") from exc

    host_l = host.lower()
    if host_l.endswith("."):
        raise EndpointPolicyError("Trailing-dot hostnames are forbidden.")

    # Reject non-canonical numeric/octal/hex/shortened IPv4 representations (e.g., 127.1, 2130706433, 0x7f000001, 0177.0.0.1)
    labels = host_l.split(".")
    if all(_NUMERIC_LIKE_LABEL_RE.match(lbl) for lbl in labels):
        try:
            parsed_ip = ipaddress.ip_address(host_l)
        except ValueError as exc:
            raise EndpointPolicyError(f"Non-canonical numeric IPv4 host rejected: {host!r}") from exc
        if str(parsed_ip) != host_l:
            raise EndpointPolicyError(f"Non-canonical IP host rejected: {host!r}")

    if not allow_internal:
        if host_l not in ALLOWED_LOOPBACK_HOSTS:
            raise EndpointPolicyError(
                f"Endpoint host {host!r} is not in the loopback allowlist (127.0.0.1, localhost, ::1). "
                f"Set {INTERNAL_OPT_IN_ENV}=1 only for trusted RFC1918/ULA internal servers."
            )
    else:
        # Even with internal opt-in, reject obvious public/cloud/suffix tricks on raw literal IPs immediately
        try:
            ip = ipaddress.ip_address(host_l)
            allowed, _ = _is_ip_allowed(str(ip), allow_internal=True)
            if not allowed:
                raise EndpointPolicyError(f"IP address {host!r} is forbidden even under internal opt-in.")
        except ValueError:
            pass

    return host_l


def validate_endpoint(url: str, *, allow_internal: bool = False) -> Endpoint:
    """Structurally parse, policy-check, and DNS-pin an Ollama endpoint URL."""
    if allow_internal and os.environ.get(INTERNAL_OPT_IN_ENV) != "1":
        raise EndpointPolicyError(
            f"Internal non-loopback endpoint access requires explicit {INTERNAL_OPT_IN_ENV}=1 in the environment."
        )
    if not isinstance(url, str) or not url or url != url.strip():
        raise EndpointPolicyError("Endpoint URL must be a non-empty string without leading/trailing whitespace.")
    if any(ord(c) < 32 or ord(c) == 127 for c in url):
        raise EndpointPolicyError("Endpoint URL contains control characters.")
    if "?" in url or "#" in url:
        raise EndpointPolicyError("Endpoint URL must not contain query strings or fragments.")

    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise EndpointPolicyError(f"Unsupported endpoint scheme: {parts.scheme!r}. Only http/https allowed.")
    if "@" in parts.netloc or parts.username is not None or parts.password is not None:
        raise EndpointPolicyError("Credentials in endpoint URL are forbidden.")
    if parts.path not in ("", "/"):
        raise EndpointPolicyError(f"Unexpected base path in endpoint URL: {parts.path!r}.")

    try:
        port = parts.port
    except ValueError as exc:
        raise EndpointPolicyError("Malformed port in endpoint URL.") from exc
    if port is None:
        port = 443 if scheme == "https" else 80
    if not (1 <= port <= 65535):
        raise EndpointPolicyError(f"Invalid port: {port}")

    host_l = _validate_host_syntax(parts.hostname or "", parts.netloc, allow_internal=allow_internal)

    # Validate IP literals purely in memory (zero DNS / socket.getaddrinfo call!)
    try:
        lit_ip = ipaddress.ip_address(host_l)
    except ValueError:
        lit_ip = None

    pinned_ip: Optional[str] = None
    pinned_family: Optional[int] = None
    all_loopback = True

    if lit_ip is not None:
        addr_ip = str(lit_ip)
        allowed, is_lb = _is_ip_allowed(addr_ip, allow_internal=allow_internal)
        if not allowed:
            raise EndpointPolicyError(
                f"IP address {addr_ip!r} violates endpoint policy (allow_internal={allow_internal})."
            )
        pinned_ip = addr_ip
        pinned_family = socket.AF_INET6 if isinstance(lit_ip, ipaddress.IPv6Address) else socket.AF_INET
        all_loopback = is_lb
    else:
        try:
            infos = socket.getaddrinfo(host_l, port, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise EndpointPolicyError(f"Failed to resolve endpoint host {host_l!r}: {exc}") from exc

        if not infos:
            raise EndpointPolicyError(f"DNS resolution returned no addresses for {host_l!r}.")

        for fam, _socktype, _proto, _canon, sockaddr in infos:
            if fam not in (socket.AF_INET, socket.AF_INET6):
                continue
            addr_ip = sockaddr[0]
            if "%" in addr_ip:
                raise EndpointPolicyError(f"Scoped IPv6 address rejected: {addr_ip!r}")
            allowed, is_lb = _is_ip_allowed(addr_ip, allow_internal=allow_internal)
            if not allowed:
                raise EndpointPolicyError(
                    f"Resolved address {addr_ip!r} for host {host_l!r} violates endpoint policy "
                    f"(allow_internal={allow_internal})."
                )
            if not is_lb:
                all_loopback = False
            if pinned_ip is None:
                pinned_ip = addr_ip
                pinned_family = fam

    if pinned_ip is None or pinned_family is None:
        raise EndpointPolicyError(f"No usable IPv4/IPv6 stream address resolved for {host_l!r}.")

    host_display = f"[{host_l}]" if ":" in host_l else host_l
    canonical_url = f"{scheme}://{host_display}:{port}"
    return Endpoint(
        scheme=scheme,
        host=host_l,
        port=port,
        resolved_ip=pinned_ip,
        family=pinned_family,
        allow_internal=allow_internal,
        is_loopback=all_loopback,
        canonical_url=canonical_url,
    )


def _canonical_sha256(obj: Any) -> str:
    encoded = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _parse_sha256_digest(raw: Any) -> str:
    if not isinstance(raw, str):
        raise LLMTransportError(f"Missing or non-string model digest: {raw!r}")
    m = _SHA256_RE.fullmatch(raw.strip())
    if not m:
        raise LLMTransportError(f"Malformed SHA-256 model digest: {raw!r}")
    return m.group(1).lower()


def _assert_no_cloud_indicators(obj: Any, context: str) -> None:
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            kl = str(k).lower()
            if kl in _CLOUD_KEY_NAMES and v:
                raise CloudModelRejectedError(f"Cloud/remote model indicator {k!r}={v!r} detected in {context}.")
            if kl == "cloud" and v is True:
                raise CloudModelRejectedError(f"Cloud model flag detected in {context}.")
            if kl == "modelfile" and isinstance(v, str):
                for line in v.splitlines():
                    stripped = line.strip()
                    if stripped.upper().startswith("FROM ") and re.search(r"https?://", stripped, re.IGNORECASE):
                        raise CloudModelRejectedError(f"Remote FROM URL detected in modelfile ({context}).")
            _assert_no_cloud_indicators(v, context)
    elif isinstance(obj, list):
        for item in obj:
            _assert_no_cloud_indicators(item, context)


def _validate_schema_node(val: Any, spec: Mapping[str, Any], path: str) -> None:
    expected_type = spec.get("type")
    if expected_type == "boolean":
        if not isinstance(val, bool):
            raise LLMTransportError(f"Field {path!r} must be boolean.")
    elif expected_type == "integer":
        if isinstance(val, bool) or not isinstance(val, int):
            raise LLMTransportError(f"Field {path!r} must be integer.")
    elif expected_type == "number":
        if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(float(val)):
            raise LLMTransportError(f"Field {path!r} must be finite number.")
    elif expected_type == "string":
        if not isinstance(val, str):
            raise LLMTransportError(f"Field {path!r} must be string.")
    elif expected_type == "array":
        if not isinstance(val, list):
            raise LLMTransportError(f"Field {path!r} must be array.")
        item_spec = spec.get("items")
        if isinstance(item_spec, Mapping):
            for idx, item in enumerate(val):
                _validate_schema_node(item, item_spec, f"{path}[{idx}]")
    elif expected_type == "object":
        if not isinstance(val, dict):
            raise LLMTransportError(f"Field {path!r} must be object.")
        req = spec.get("required") or []
        missing = [k for k in req if k not in val]
        if missing:
            raise LLMTransportError(f"Object {path!r} missing required keys: {missing}")
        props = spec.get("properties") or {}
        for k, sub_spec in props.items():
            if k in val and isinstance(sub_spec, Mapping):
                _validate_schema_node(val[k], sub_spec, f"{path}.{k}")
    if "enum" in spec and val not in spec["enum"]:
        raise LLMTransportError(f"Field {path!r} value {val!r} not in enum {spec['enum']!r}.")


def _validate_schema_minimal(parsed: Any, schema: Mapping[str, Any]) -> None:
    if not isinstance(parsed, dict):
        raise LLMTransportError("Model completion JSON must be an object.")
    _validate_schema_node(parsed, schema, "$")


class AtlasLLMClient:
    """Direct-to-pinned-IP Ollama HTTP client with zero proxy/redirect/cloud leakage."""

    def __init__(
        self,
        endpoint: str = DEFAULT_OLLAMA_ENDPOINT,
        *,
        timeout_s: float = 120.0,
        allow_internal: Optional[bool] = None,
        max_request_bytes: int = 2_000_000,
        max_response_bytes: int = 2_000_000,
    ) -> None:
        if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)) or not math.isfinite(float(timeout_s)) or float(timeout_s) <= 0:
            raise ValueError("timeout_s must be a positive finite number.")
        if isinstance(max_request_bytes, bool) or not isinstance(max_request_bytes, int) or max_request_bytes <= 0:
            raise ValueError("max_request_bytes must be a positive integer.")
        if isinstance(max_response_bytes, bool) or not isinstance(max_response_bytes, int) or max_response_bytes <= 0:
            raise ValueError("max_response_bytes must be a positive integer.")
        env_allows_internal = os.environ.get(INTERNAL_OPT_IN_ENV) == "1"
        if allow_internal is True and not env_allows_internal:
            raise EndpointPolicyError(
                f"Internal non-loopback endpoints require {INTERNAL_OPT_IN_ENV}=1 in the environment."
            )
        effective_allow_internal = env_allows_internal if allow_internal is None else (bool(allow_internal) and env_allows_internal)
        self.endpoint: Endpoint = validate_endpoint(endpoint, allow_internal=effective_allow_internal)
        self.timeout_s = float(timeout_s)
        self.max_request_bytes = int(max_request_bytes)
        self.max_response_bytes = int(max_response_bytes)

    def _open_connection(self) -> http.client.HTTPConnection:
        if self.endpoint.scheme == "https":
            ctx = ssl.create_default_context()
            conn: http.client.HTTPConnection = http.client.HTTPSConnection(
                self.endpoint.resolved_ip,
                self.endpoint.port,
                timeout=self.timeout_s,
                context=ctx,
            )
        else:
            conn = http.client.HTTPConnection(
                self.endpoint.resolved_ip,
                self.endpoint.port,
                timeout=self.timeout_s,
            )
        return conn

    def _request_json(self, method: str, path: str, body_obj: Optional[Mapping[str, Any]] = None) -> Tuple[Dict[str, Any], bytes]:
        if (method, path) not in ALLOWED_ROUTES:
            raise LLMTransportError(f"Route {method} {path} is forbidden by ATLAS Local-AI client policy.")
        payload_bytes = (
            json.dumps(body_obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
            if body_obj is not None
            else None
        )
        host_hdr = f"[{self.endpoint.host}]:{self.endpoint.port}" if ":" in self.endpoint.host else f"{self.endpoint.host}:{self.endpoint.port}"
        headers = {
            "Host": host_hdr,
            "Accept": "application/json",
            "Connection": "close",
        }
        if payload_bytes is not None:
            if len(payload_bytes) > self.max_request_bytes:
                raise LLMTransportError(
                    f"Request payload ({len(payload_bytes)} bytes) exceeded max_request_bytes ({self.max_request_bytes})."
                )
            headers["Content-Type"] = "application/json"
            headers["Content-Length"] = str(len(payload_bytes))

        conn = self._open_connection()
        try:
            conn.connect()
            if conn.sock is not None:
                peer_ip = conn.sock.getpeername()[0]
                allowed, _ = _is_ip_allowed(peer_ip, allow_internal=self.endpoint.allow_internal)
                if not allowed:
                    raise EndpointPolicyError(f"Connected peer IP {peer_ip!r} violates endpoint policy.")
            conn.request(method, path, body=payload_bytes, headers=headers)
            resp = conn.getresponse()
            if 300 <= resp.status < 400:
                raise LLMTransportError(f"HTTP redirect ({resp.status}) rejected by Local-AI transport.")
            raw = resp.read(self.max_response_bytes + 1)
            if len(raw) > self.max_response_bytes:
                raise LLMTransportError(f"Response exceeded max_response_bytes ({self.max_response_bytes}).")
            if resp.status != 200:
                snippet = raw[:200].decode("utf-8", errors="replace")
                raise LLMTransportError(f"Ollama returned HTTP {resp.status} for {path}: {snippet}")
        except LLMTransportError:
            raise
        except (OSError, http.client.HTTPException, ssl.SSLError) as exc:
            raise LLMTransportError(f"Local Ollama connection failed at {self.endpoint.canonical_url}: {exc}") from exc
        finally:
            try:
                conn.close()
            except Exception:
                pass

        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise LLMTransportError(f"Invalid JSON returned from {path}: {exc}") from exc
        if not isinstance(parsed, dict):
            raise LLMTransportError(f"Expected JSON object from {path}, got {type(parsed).__name__}.")
        return parsed, raw

    def _find_tag_entry(self, model: str) -> Dict[str, Any]:
        tags_data, _ = self._request_json("GET", "/api/tags")
        models = tags_data.get("models")
        if not isinstance(models, list):
            raise LLMTransportError("Malformed /api/tags response: 'models' list missing.")
        for entry in models:
            if not isinstance(entry, dict):
                continue
            if entry.get("name") == model or entry.get("model") == model:
                return entry
        raise LLMTransportError(f"Model {model!r} is not installed in local Ollama at {self.endpoint.canonical_url}.")

    def list_models(self) -> List[Dict[str, Any]]:
        tags_data, _ = self._request_json("GET", "/api/tags")
        models = tags_data.get("models")
        if not isinstance(models, list):
            raise LLMTransportError("Malformed /api/tags response: 'models' list missing.")
        out: List[Dict[str, Any]] = []
        for entry in models:
            if not isinstance(entry, dict):
                continue
            try:
                _assert_no_cloud_indicators(entry, "/api/tags")
            except CloudModelRejectedError:
                continue
            out.append(dict(entry))
        return out

    def inspect_model(self, model: str) -> ModelIdentity:
        if not isinstance(model, str) or not model.strip():
            raise LLMTransportError("Model name must be a non-empty string.")
        entry = self._find_tag_entry(model)
        _assert_no_cloud_indicators(entry, "/api/tags")
        digest = _parse_sha256_digest(entry.get("digest"))

        show_data, _ = self._request_json("POST", "/api/show", {"model": model})
        _assert_no_cloud_indicators(show_data, "/api/show")
        show_sha = _canonical_sha256(show_data)
        details = show_data.get("details") if isinstance(show_data.get("details"), dict) else {}
        if not details and isinstance(entry.get("details"), dict):
            details = entry["details"]

        ollama_ver = ""
        try:
            ver_data, _ = self._request_json("GET", "/api/version")
            if isinstance(ver_data.get("version"), str):
                ollama_ver = ver_data["version"].strip()
        except LLMTransportError:
            ollama_ver = ""

        return ModelIdentity(
            name=model,
            digest=digest,
            show_sha256=show_sha,
            show_metadata=dict(details),
            parameter_size=str(details.get("parameter_size", "")),
            quantization_level=str(details.get("quantization_level", "")),
            family=str(details.get("family", "")),
            ollama_version=ollama_ver,
            is_local_verified=True,
        )

    def verify_model_unchanged(self, model: ModelIdentity) -> None:
        entry = self._find_tag_entry(model.name)
        _assert_no_cloud_indicators(entry, "/api/tags post-check")
        current_digest = _parse_sha256_digest(entry.get("digest"))
        if current_digest != model.digest:
            raise ModelMutationError(
                f"Model {model.name!r} digest mutated during run: expected {model.digest}, observed {current_digest}."
            )

    def complete_json(
        self,
        *,
        model: ModelIdentity,
        system: str,
        payload: dict,
        schema: dict,
        seed: int,
        temperature: float,
        num_ctx: int = 4096,
        num_predict: int = 512,
        recheck_digest: bool = True,
    ) -> Completion:
        if not model.is_local_verified:
            raise CloudModelRejectedError("Refusing inference on unverified ModelIdentity; call inspect_model() first.")
        _parse_sha256_digest(model.digest)

        user_content = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        gen_options = {
            "temperature": float(temperature),
            "seed": int(seed),
            "num_ctx": int(num_ctx),
            "num_predict": int(num_predict),
        }
        req_body = {
            "model": model.name,
            "stream": False,
            "format": schema,
            "options": gen_options,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user_content},
            ],
        }
        req_sha256 = hashlib.sha256(
            json.dumps(req_body, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()

        t0 = time.perf_counter()
        try:
            resp_data, raw_bytes = self._request_json("POST", "/api/chat", req_body)
        except LLMTransportError:
            if recheck_digest:
                try:
                    self.verify_model_unchanged(model)
                except ModelMutationError:
                    raise
                except Exception:
                    pass
            raise
        latency_ms = (time.perf_counter() - t0) * 1000.0
        _assert_no_cloud_indicators(resp_data, "/api/chat")

        # Always check for mid-run model digest mutation BEFORE JSON/schema/truncation checks
        # so a mutated model returning malformed/truncated output can NEVER mask ModelMutationError!
        if recheck_digest:
            self.verify_model_unchanged(model)

        if resp_data.get("done") is not True:
            raise LLMTransportError(f"Incomplete Ollama response: done={resp_data.get('done')!r}")
        done_reason = str(resp_data.get("done_reason") or "stop")
        if done_reason == "length":
            raise LLMTransportError("Model completion truncated (done_reason='length').")

        msg = resp_data.get("message")
        if not isinstance(msg, dict) or not isinstance(msg.get("content"), str):
            raise LLMTransportError("Malformed /api/chat response: missing message.content string.")
        raw_content = msg["content"]
        try:
            parsed = json.loads(raw_content)
        except json.JSONDecodeError as exc:
            raise LLMTransportError(f"Model returned invalid JSON content: {exc}") from exc

        _validate_schema_minimal(parsed, schema)

        return Completion(
            raw_text=raw_content,
            parsed_json=parsed,
            response_sha256=hashlib.sha256(raw_bytes).hexdigest(),
            model_name=model.name,
            model_digest=model.digest,
            latency_ms=latency_ms,
            done_reason=done_reason,
            request_sha256=req_sha256,
            generation_options=dict(gen_options),
        )
