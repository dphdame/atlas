"""Slice 1 RED-first TDD tests for atlas_llm_client loopback security & Ollama model identity."""

from __future__ import annotations

import contextlib
import hashlib
import http.server
import json
import os
import socket
import threading
import unittest
from typing import Any, Dict, Iterator, List, Tuple

import atlas_llm_client as client_mod
from atlas_ai_types import ModelIdentity


@contextlib.contextmanager
def _swap_attr(obj: Any, attr: str, value: Any) -> Iterator[None]:
    orig = getattr(obj, attr)
    setattr(obj, attr, value)
    try:
        yield
    finally:
        setattr(obj, attr, orig)


@contextlib.contextmanager
def _swap_env(updates: Dict[str, str]) -> Iterator[None]:
    saved = {k: os.environ.get(k) for k in updates}
    os.environ.update(updates)
    try:
        yield
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


class _FixtureOllamaState:
    def __init__(self) -> None:
        self.digest = "a" * 64
        self.tags_extra: Dict[str, Any] = {}
        self.show_extra: Dict[str, Any] = {}
        self.chat_response: Dict[str, Any] = {
            "model": "qwen2.5:14b",
            "message": {"role": "assistant", "content": json.dumps({"ok": True})},
            "done": True,
            "done_reason": "stop",
        }
        self.chat_status = 200
        self.chat_raw_override: bytes | None = None
        self.redirect_target: str | None = None
        self.mutate_digest_on_chat: str | None = None
        self.requests_seen: List[Tuple[str, str, bytes]] = []


def _start_fixture_server(state: _FixtureOllamaState, host: str = "127.0.0.1"):
    family = socket.AF_INET6 if ":" in host else socket.AF_INET

    class _Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_json(self, code: int, obj: Any) -> None:
            raw = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            state.requests_seen.append(("GET", self.path, b""))
            if state.redirect_target:
                self.send_response(302)
                self.send_header("Location", state.redirect_target)
                self.end_headers()
                return
            if self.path == "/api/tags":
                entry = {
                    "name": "qwen2.5:14b",
                    "model": "qwen2.5:14b",
                    "digest": state.digest,
                    "size": 9_000_000_000,
                    "details": {
                        "family": "qwen2",
                        "parameter_size": "14.8B",
                        "quantization_level": "Q4_K_M",
                    },
                }
                entry.update(state.tags_extra)
                self._send_json(200, {"models": [entry]})
                return
            self._send_json(404, {"error": "not found"})

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length) if length > 0 else b""
            state.requests_seen.append(("POST", self.path, body))
            if state.redirect_target:
                self.send_response(302)
                self.send_header("Location", state.redirect_target)
                self.end_headers()
                return
            if self.path == "/api/show":
                payload = {
                    "modelfile": "FROM /local/blobs/sha256-abc\n",
                    "details": {
                        "family": "qwen2",
                        "parameter_size": "14.8B",
                        "quantization_level": "Q4_K_M",
                    },
                }
                payload.update(state.show_extra)
                self._send_json(200, payload)
                return
            if self.path == "/api/chat":
                if state.mutate_digest_on_chat:
                    state.digest = state.mutate_digest_on_chat
                if state.chat_raw_override is not None:
                    self.send_response(state.chat_status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(state.chat_raw_override)))
                    self.end_headers()
                    self.wfile.write(state.chat_raw_override)
                    return
                self._send_json(state.chat_status, state.chat_response)
                return
            self._send_json(404, {"error": "not found"})

    class _Server(http.server.ThreadingHTTPServer):
        address_family = family
        allow_reuse_address = True

    srv = _Server((host, 0), _Handler)
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    return srv, port


class TestEndpointSecurityPolicy(unittest.TestCase):
    """Fail-closed URL parsing, DNS validation, and zero-connection guarantees."""

    def test_valid_loopback_endpoints_ipv4_localhost_ipv6(self):
        ep4 = client_mod.validate_endpoint("http://127.0.0.1:11434")
        self.assertEqual(ep4.resolved_ip, "127.0.0.1")
        self.assertTrue(ep4.is_loopback)
        self.assertFalse(ep4.allow_internal)

        ep6 = client_mod.validate_endpoint("http://[::1]:11434")
        self.assertEqual(ep6.resolved_ip, "::1")
        self.assertTrue(ep6.is_loopback)

        ep_local = client_mod.validate_endpoint("http://localhost:11434")
        self.assertTrue(ep_local.is_loopback)
        self.assertIn(ep_local.resolved_ip, ("127.0.0.1", "::1"))

    def test_rejects_malformed_tricky_and_cloud_urls_with_zero_connections(self):
        bad_urls = [
            "https://api.openai.com/v1",
            "https://api.anthropic.com",
            "http://169.254.169.254:80",
            "http://0.0.0.0:11434",
            "http://127.1:11434",
            "http://2130706433:11434",
            "http://0x7f000001:11434",
            "http://0177.0.0.1:11434",
            "http://localhost.evil.com:11434",
            "http://127.0.0.1.nip.io:11434",
            "http://user:pass@127.0.0.1:11434",
            "http://127.0.0.1:11434?x=1",
            "http://127.0.0.1:11434#frag",
            "http://127.0.0.1:11434/extra/path",
            "http://[::1%25lo0]:11434",
            "file:///etc/passwd",
            "ftp://127.0.0.1:21",
            "http://10.0.0.5:11434",
            "http://192.168.1.50:11434",
        ]
        connect_calls: List[Any] = []
        orig_connect = socket.socket.connect

        def spy_connect(sock, addr):
            connect_calls.append(addr)
            return orig_connect(sock, addr)

        with _swap_attr(socket.socket, "connect", spy_connect):
            for u in bad_urls:
                with self.subTest(url=u):
                    with self.assertRaises(client_mod.EndpointPolicyError):
                        client_mod.validate_endpoint(u, allow_internal=False)
        self.assertEqual(connect_calls, [], f"Rejected URLs must make zero connections: {connect_calls}")

    def test_internal_opt_in_only_allows_rfc1918_and_ula_and_requires_exact_env_1(self):
        # Direct validate_endpoint(..., allow_internal=True) ALSO requires ATLAS_ALLOW_INTERNAL_ENDPOINT=1!
        with _swap_env({client_mod.INTERNAL_OPT_IN_ENV: ""}):
            with self.assertRaises(client_mod.EndpointPolicyError):
                client_mod.validate_endpoint("http://10.20.30.40:11434", allow_internal=True)

        # RFC1918 and ULA allowed when env ATLAS_ALLOW_INTERNAL_ENDPOINT=1 and allow_internal=True
        with _swap_env({client_mod.INTERNAL_OPT_IN_ENV: "1"}):
            ep_rfc = client_mod.validate_endpoint("http://10.20.30.40:11434", allow_internal=True)
            self.assertEqual(ep_rfc.resolved_ip, "10.20.30.40")
            self.assertTrue(ep_rfc.allow_internal)
            self.assertFalse(ep_rfc.is_loopback)

            ep_ula = client_mod.validate_endpoint("http://[fd12:3456:789a::1]:11434", allow_internal=True)
            self.assertTrue(ep_ula.allow_internal)

            # Public, cloud metadata, link-local, unspecified, CGNAT remain strictly forbidden even with allow_internal=True
            for forbidden in (
                "http://8.8.8.8:11434",
                "http://169.254.169.254:11434",
                "http://[fe80::1]:11434",
                "http://0.0.0.0:11434",
                "http://100.64.0.1:11434",
                "http://224.0.0.1:11434",
            ):
                with self.subTest(forbidden=forbidden):
                    with self.assertRaises(client_mod.EndpointPolicyError):
                        client_mod.validate_endpoint(forbidden, allow_internal=True)

        # Non-exact env values ("true", "yes", "2") must NOT enable internal endpoints
        for bogus_env in ("true", "TRUE", "yes", "2", "1 "):
            with _swap_env({client_mod.INTERNAL_OPT_IN_ENV: bogus_env}):
                with self.assertRaises(client_mod.EndpointPolicyError):
                    client_mod.AtlasLLMClient("http://10.20.30.40:11434")

    def test_poisoned_and_mixed_dns_resolution_rejected(self):
        # Poisoned localhost -> external IP
        poisoned = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 11434))]
        with _swap_attr(socket, "getaddrinfo", lambda *a, **kw: poisoned):
            with self.assertRaises(client_mod.EndpointPolicyError):
                client_mod.validate_endpoint("http://localhost:11434")

        # Mixed answers: one loopback + one external IP -> MUST reject entire endpoint
        mixed = [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 11434)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 11434)),
        ]
        with _swap_attr(socket, "getaddrinfo", lambda *a, **kw: mixed):
            with self.assertRaises(client_mod.EndpointPolicyError):
                client_mod.validate_endpoint("http://localhost:11434")

        # Empty DNS result -> reject
        with _swap_attr(socket, "getaddrinfo", lambda *a, **kw: []):
            with self.assertRaises(client_mod.EndpointPolicyError):
                client_mod.validate_endpoint("http://localhost:11434")


class TestTransportAndModelIdentity(unittest.TestCase):
    """Live loopback fixture server tests for transport, rebinding, proxies, cloud models, digests."""

    def test_ipv4_inspect_and_complete_json_pins_ip_ignores_proxies_and_captures_digests(self):
        state = _FixtureOllamaState()
        srv, port = _start_fixture_server(state, "127.0.0.1")
        try:
            getaddr_calls: List[Any] = []
            connect_addrs: List[Any] = []
            orig_getaddr = socket.getaddrinfo
            orig_connect = socket.socket.connect

            # Simulate DNS rebinding: first resolution returns 127.0.0.1, second would return 8.8.8.8!
            def rebinding_getaddr(host, p, *args, **kwargs):
                getaddr_calls.append((host, p))
                if host == "localhost":
                    if len(getaddr_calls) == 1:
                        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", int(p)))]
                    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", int(p)))]
                return orig_getaddr(host, p, *args, **kwargs)

            def spy_connect(sock, addr):
                connect_addrs.append(addr)
                return orig_connect(sock, addr)

            with _swap_env(
                {"HTTP_PROXY": "http://198.51.100.9:8080", "HTTPS_PROXY": "http://198.51.100.9:8080", "ALL_PROXY": "http://198.51.100.9:8080"},
            ), _swap_attr(socket, "getaddrinfo", rebinding_getaddr), _swap_attr(socket.socket, "connect", spy_connect):
                client = client_mod.AtlasLLMClient(f"http://localhost:{port}", timeout_s=10.0)
                ident = client.inspect_model("qwen2.5:14b")
                self.assertTrue(ident.is_local_verified)
                self.assertEqual(ident.digest, state.digest)
                self.assertEqual(len(ident.show_sha256), 64)
                self.assertNotEqual(ident.show_sha256, ident.digest)

                comp = client.complete_json(
                    model=ident,
                    system="You are a coder.",
                    payload={"text": "Sample"},
                    schema={"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]},
                    seed=42,
                    temperature=0.0,
                )
                self.assertEqual(comp.parsed_json, {"ok": True})
                self.assertEqual(comp.model_digest, state.digest)

            # All socket connections went strictly to pinned 127.0.0.1 (zero proxy, zero rebinding to 8.8.8.8!)
            self.assertGreaterEqual(len(connect_addrs), 3)
            for addr in connect_addrs:
                self.assertEqual(addr[0], "127.0.0.1", f"Non-loopback socket connection: {addr}")
        finally:
            srv.shutdown()
            srv.server_close()

    def test_ipv6_loopback_transport_works(self):
        state = _FixtureOllamaState()
        srv, port = _start_fixture_server(state, "::1")
        try:
            client = client_mod.AtlasLLMClient(f"http://[::1]:{port}", timeout_s=10.0)
            ident = client.inspect_model("qwen2.5:14b")
            self.assertEqual(ident.digest, state.digest)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_rejects_cloud_backed_local_model_with_zero_corpus_transmitted(self):
        state = _FixtureOllamaState()
        state.tags_extra = {"remote_host": "https://ollama.com", "remote_model": "gpt-cloud:latest"}
        srv, port = _start_fixture_server(state, "127.0.0.1")
        try:
            client = client_mod.AtlasLLMClient(f"http://127.0.0.1:{port}", timeout_s=10.0)
            with self.assertRaises(client_mod.CloudModelRejectedError):
                client.inspect_model("qwen2.5:14b")
            # Zero /api/chat requests ever sent!
            chat_calls = [r for r in state.requests_seen if r[1] == "/api/chat"]
            self.assertEqual(chat_calls, [])
        finally:
            srv.shutdown()
            srv.server_close()

    def test_rejects_cloud_indicator_in_show_and_chat_response(self):
        state = _FixtureOllamaState()
        state.show_extra = {"remote_host": "https://api.cloud.example"}
        srv, port = _start_fixture_server(state, "127.0.0.1")
        try:
            client = client_mod.AtlasLLMClient(f"http://127.0.0.1:{port}", timeout_s=10.0)
            with self.assertRaises(client_mod.CloudModelRejectedError):
                client.inspect_model("qwen2.5:14b")
        finally:
            srv.shutdown()
            srv.server_close()

        state2 = _FixtureOllamaState()
        state2.chat_response["remote_host"] = "https://remote.example"
        srv2, port2 = _start_fixture_server(state2, "127.0.0.1")
        try:
            client = client_mod.AtlasLLMClient(f"http://127.0.0.1:{port2}", timeout_s=10.0)
            ident = client.inspect_model("qwen2.5:14b")
            with self.assertRaises(client_mod.CloudModelRejectedError):
                client.complete_json(
                    model=ident, system="sys", payload={}, schema={"type": "object"}, seed=1, temperature=0.0
                )
        finally:
            srv2.shutdown()
            srv2.server_close()

    def test_rejects_redirect_missing_digest_mutation_malformed_json_truncation_oversize_unavailable(self):
        # 1. Redirect disabled
        st_red = _FixtureOllamaState()
        st_red.redirect_target = "https://evil.example/api/tags"
        srv, port = _start_fixture_server(st_red, "127.0.0.1")
        try:
            client = client_mod.AtlasLLMClient(f"http://127.0.0.1:{port}", timeout_s=5.0)
            with self.assertRaises(client_mod.LLMTransportError):
                client.inspect_model("qwen2.5:14b")
        finally:
            srv.shutdown()
            srv.server_close()

        # 2. Missing/malformed digest
        st_dig = _FixtureOllamaState()
        st_dig.digest = "not-a-sha256"
        srv, port = _start_fixture_server(st_dig, "127.0.0.1")
        try:
            client = client_mod.AtlasLLMClient(f"http://127.0.0.1:{port}", timeout_s=5.0)
            with self.assertRaises(client_mod.LLMTransportError):
                client.inspect_model("qwen2.5:14b")
        finally:
            srv.shutdown()
            srv.server_close()

        # 3. Digest mutation detected immediately after inference
        st_mut = _FixtureOllamaState()
        st_mut.mutate_digest_on_chat = "b" * 64
        srv, port = _start_fixture_server(st_mut, "127.0.0.1")
        try:
            client = client_mod.AtlasLLMClient(f"http://127.0.0.1:{port}", timeout_s=5.0)
            ident = client.inspect_model("qwen2.5:14b")
            with self.assertRaises(client_mod.ModelMutationError):
                client.complete_json(
                    model=ident,
                    system="sys",
                    payload={"text": "x"},
                    schema={"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]},
                    seed=1,
                    temperature=0.0,
                )
        finally:
            srv.shutdown()
            srv.server_close()

        # 4. Malformed JSON + truncated completion + oversized payload
        st_bad = _FixtureOllamaState()
        st_bad.chat_response = {"model": "qwen2.5:14b", "message": {"content": "{broken json"}, "done": True, "done_reason": "stop"}
        srv, port = _start_fixture_server(st_bad, "127.0.0.1")
        try:
            client = client_mod.AtlasLLMClient(f"http://127.0.0.1:{port}", timeout_s=5.0, max_response_bytes=4096)
            ident = client.inspect_model("qwen2.5:14b")
            with self.assertRaises(client_mod.LLMTransportError):
                client.complete_json(model=ident, system="sys", payload={}, schema={"type": "object"}, seed=1, temperature=0.0)

            st_bad.chat_response = {"model": "qwen2.5:14b", "message": {"content": '{"ok": true}'}, "done": True, "done_reason": "length"}
            with self.assertRaises(client_mod.LLMTransportError):
                client.complete_json(model=ident, system="sys", payload={}, schema={"type": "object"}, seed=1, temperature=0.0)

            st_bad.chat_raw_override = b" " * 8000
            with self.assertRaises(client_mod.LLMTransportError):
                client.complete_json(model=ident, system="sys", payload={}, schema={"type": "object"}, seed=1, temperature=0.0)
        finally:
            srv.shutdown()
            srv.server_close()

        # 5. Unavailable service (closed port)
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        closed_port = sock.getsockname()[1]
        sock.close()
        client = client_mod.AtlasLLMClient(f"http://127.0.0.1:{closed_port}", timeout_s=2.0)
        with self.assertRaises(client_mod.LLMTransportError):
            client.inspect_model("qwen2.5:14b")

    def test_nested_schema_validation_and_transport_bounds_hardening(self):
        # 1. NaN, infinite, non-positive timeouts rejected
        for bad_t in (float("nan"), float("inf"), float("-inf"), 0.0, -5.0):
            with self.assertRaises(ValueError):
                client_mod.AtlasLLMClient("http://127.0.0.1:11434", timeout_s=bad_t)

        # 2. allow_internal=True MUST NOT bypass ATLAS_ALLOW_INTERNAL_ENDPOINT=1 env opt-in!
        with _swap_env({client_mod.INTERNAL_OPT_IN_ENV: ""}):
            with self.assertRaises(client_mod.EndpointPolicyError):
                client_mod.AtlasLLMClient("http://10.20.30.40:11434", allow_internal=True)
        with _swap_env({client_mod.INTERNAL_OPT_IN_ENV: "1"}):
            c_int = client_mod.AtlasLLMClient("http://10.20.30.40:11434", allow_internal=True)
            self.assertTrue(c_int.endpoint.allow_internal)

        # 3. Recursive nested schema validation rejects object confidence, list rationale, bool-as-int, bad enum
        nested_schema = {
            "type": "object",
            "properties": {
                "assignments": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "domain_id": {"type": "string"},
                            "evidence_sentence_ids": {"type": "array", "items": {"type": "integer"}},
                            "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
                            "rationale": {"type": "string"},
                        },
                        "required": ["domain_id", "evidence_sentence_ids", "confidence", "rationale"],
                    },
                }
            },
            "required": ["assignments"],
        }
        bad_payloads = [
            {"assignments": [{"domain_id": "d1", "evidence_sentence_ids": [1], "confidence": {"level": "high"}, "rationale": "ok"}]},
            {"assignments": [{"domain_id": "d1", "evidence_sentence_ids": [1], "confidence": "high", "rationale": ["list_bad"]}]},
            {"assignments": [{"domain_id": "d1", "evidence_sentence_ids": [True], "confidence": "high", "rationale": "bool_as_int"}]},
            {"assignments": [{"domain_id": "d1", "evidence_sentence_ids": [1], "confidence": "very_high", "rationale": "bad_enum"}]},
        ]
        state = _FixtureOllamaState()
        srv, port = _start_fixture_server(state, "127.0.0.1")
        try:
            client = client_mod.AtlasLLMClient(f"http://127.0.0.1:{port}", timeout_s=5.0, max_request_bytes=1024)
            ident = client.inspect_model("qwen2.5:14b")
            for bad_obj in bad_payloads:
                state.chat_response = {
                    "model": "qwen2.5:14b",
                    "message": {"role": "assistant", "content": json.dumps(bad_obj)},
                    "done": True,
                    "done_reason": "stop",
                }
                with self.assertRaises(client_mod.LLMTransportError):
                    client.complete_json(model=ident, system="sys", payload={"text": "x"}, schema=nested_schema, seed=1, temperature=0.0)

            # 4. Outbound request size cap enforced before sending!
            with self.assertRaises(client_mod.LLMTransportError):
                client.complete_json(
                    model=ident,
                    system="sys",
                    payload={"text": "x" * 2048},
                    schema={"type": "object"},
                    seed=1,
                    temperature=0.0,
                )

            # 5. Model mutation during a malformed response MUST raise ModelMutationError (NEVER masked by LLMTransportError)!
            state.chat_response = {
                "model": "qwen2.5:14b",
                "message": {"role": "assistant", "content": "{malformed json"},
                "done": True,
                "done_reason": "stop",
            }
            state.mutate_digest_on_chat = "c" * 64
            with self.assertRaises(client_mod.ModelMutationError):
                client.complete_json(
                    model=ident,
                    system="sys",
                    payload={"text": "probe"},
                    schema={"type": "object"},
                    seed=1,
                    temperature=0.0,
                )
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
