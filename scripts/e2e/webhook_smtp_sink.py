#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
"""Receptor dual HTTP/Webhook/Telegram (:8095) y SMTP (:1025) en stdlib pura para pruebas E2E de RoSGrid."""

from __future__ import annotations

import email.policy
import hashlib
import hmac
import json
import os
import signal
import socket
import socketserver
import sys
import threading
import urllib.parse
import uuid
from collections import deque
from datetime import UTC, datetime
from email.message import EmailMessage
from email.parser import BytesParser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

_MAX_EVENTS = 5000
_MAX_HTTP_BODY_BYTES = 1_048_576
_MAX_SMTP_DATA_BYTES = 2_097_152

_EVENTS_LOCK = threading.Lock()
_EVENTS: deque[dict[str, Any]] = deque(maxlen=_MAX_EVENTS)

_CONFIG_LOCK = threading.Lock()
_SINK_CONFIG: dict[str, Any] = {
    "webhook_secret": os.environ.get("SINK_WEBHOOK_SECRET", ""),
    "strict_signature": os.environ.get("SINK_STRICT_SIGNATURE", "false").strip().lower() in {"1", "true", "yes"},
}


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _record_event(event: dict[str, Any]) -> dict[str, Any]:
    with _EVENTS_LOCK:
        _EVENTS.append(event)
    return event


def _get_events(channel_filter: str | None = None) -> list[dict[str, Any]]:
    with _EVENTS_LOCK:
        items = list(_EVENTS)
    if channel_filter:
        wanted = channel_filter.strip().lower()
        return [ev for ev in items if str(ev.get("channel", "")).lower() == wanted]
    return items


def _clear_events() -> int:
    with _EVENTS_LOCK:
        count = len(_EVENTS)
        _EVENTS.clear()
        return count


def _verify_hmac_signature(body: bytes, sig_header: str, secret: str) -> bool:
    clean_sig = sig_header.strip()
    if clean_sig.lower().startswith("sha256="):
        clean_sig = clean_sig[7:].strip()
    if not clean_sig:
        return False
    expected = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected.lower(), clean_sig.lower())


def _extract_email_body(msg: EmailMessage) -> str:
    if msg.is_multipart():
        parts: list[str] = []
        for part in msg.walk():
            if part.get_content_maintype() == "multipart":
                continue
            payload = part.get_content()
            if isinstance(payload, bytes):
                parts.append(payload.decode("utf-8", errors="replace"))
            elif payload is not None:
                parts.append(str(payload))
        return "\n".join(parts)
    content = msg.get_content()
    if isinstance(content, bytes):
        return content.decode("utf-8", errors="replace")
    return str(content) if content is not None else ""


class _SinkHttpHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _send_json(self, status_code: int, payload: dict[str, Any]) -> None:
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _read_body(self) -> bytes | None:
        raw_len = self.headers.get("Content-Length", "0").strip()
        try:
            content_len = int(raw_len)
        except ValueError:
            self._send_json(HTTPStatus.BAD_REQUEST, {"detail": "Invalid Content-Length"})
            return None
        if content_len < 0 or content_len > _MAX_HTTP_BODY_BYTES:
            self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"detail": "Payload too large"})
            return None
        return self.rfile.read(content_len) if content_len > 0 else b""

    def do_GET(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.path == "/health":
            self._send_json(
                HTTPStatus.OK,
                {
                    "status": "ok",
                    "service": "webhook-smtp-sink",
                    "events_count": len(_get_events()),
                },
            )
            return

        if parsed.path == "/__sink/events":
            qs = urllib.parse.parse_qs(parsed.query)
            channel_filter = qs.get("channel", [None])[0]
            events = _get_events(channel_filter)
            self._send_json(HTTPStatus.OK, {"count": len(events), "events": events})
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"detail": "Not found"})

    def do_DELETE(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.path == "/__sink/events":
            cleared_count = _clear_events()
            self._send_json(HTTPStatus.OK, {"cleared": True, "cleared_count": cleared_count})
            return
        self._send_json(HTTPStatus.NOT_FOUND, {"detail": "Not found"})

    def do_PUT(self) -> None:
        self.do_POST()

    def do_POST(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        body = self._read_body()
        if body is None:
            return

        if parsed.path == "/__sink/config":
            try:
                cfg_data = json.loads(body.decode("utf-8") or "{}")
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._send_json(HTTPStatus.BAD_REQUEST, {"detail": "Invalid JSON config"})
                return
            if not isinstance(cfg_data, dict):
                self._send_json(HTTPStatus.BAD_REQUEST, {"detail": "Config must be a JSON object"})
                return
            with _CONFIG_LOCK:
                if "webhook_secret" in cfg_data:
                    _SINK_CONFIG["webhook_secret"] = str(cfg_data["webhook_secret"] or "")
                if "strict_signature" in cfg_data:
                    _SINK_CONFIG["strict_signature"] = bool(cfg_data["strict_signature"])
                snapshot = dict(_SINK_CONFIG)
            self._send_json(HTTPStatus.OK, {"updated": True, "strict_signature": snapshot["strict_signature"]})
            return

        qs = urllib.parse.parse_qs(parsed.query)
        with _CONFIG_LOCK:
            configured_secret = str(_SINK_CONFIG["webhook_secret"] or "")
            strict_sig = bool(_SINK_CONFIG["strict_signature"])
        verify_secret = str(qs.get("secret", [configured_secret])[0] or "")

        sig_hdr = self.headers.get("X-RoSGrid-Signature", "")
        sig_256_hdr = self.headers.get("X-RoSGrid-Signature-256", "")
        effective_sig = sig_hdr or sig_256_hdr

        signature_valid: bool | None = None
        if verify_secret:
            signature_valid = bool(effective_sig) and _verify_hmac_signature(body, effective_sig, verify_secret)
            if strict_sig and not signature_valid:
                self._send_json(HTTPStatus.UNAUTHORIZED, {"detail": "Invalid X-RoSGrid-Signature"})
                return

        raw_text = body.decode("utf-8", errors="replace")
        parsed_payload: Any = None
        try:
            parsed_payload = json.loads(raw_text) if raw_text.strip() else None
        except json.JSONDecodeError:
            parsed_payload = None

        path_lower = parsed.path.lower()
        channel = "telegram" if ("telegram" in path_lower or "/bot" in path_lower or "sendmessage" in path_lower) else "webhook"

        headers_dict = {k.lower(): v for k, v in self.headers.items()}
        event = _record_event(
            {
                "id": str(uuid.uuid4()),
                "channel": channel,
                "timestamp": _now_iso(),
                "method": self.command,
                "path": parsed.path,
                "headers": headers_dict,
                "payload": parsed_payload,
                "raw_body": raw_text,
                "signature_header": sig_hdr or None,
                "signature_256_header": sig_256_hdr or None,
                "signature_valid": signature_valid,
            }
        )
        self._send_json(
            HTTPStatus.OK,
            {
                "accepted": True,
                "id": event["id"],
                "channel": channel,
                "signature_valid": signature_valid,
            },
        )


def _extract_smtp_address(arg: str) -> str:
    start = arg.find("<")
    end = arg.find(">", start + 1)
    if start != -1 and end != -1:
        return arg[start + 1 : end].strip()
    return arg.split(":", 1)[-1].strip()


class _SinkSmtpHandler(socketserver.StreamRequestHandler):
    def _reply(self, code: int, message: str) -> None:
        self.wfile.write(f"{code} {message}\r\n".encode("utf-8"))
        self.wfile.flush()

    def handle(self) -> None:
        self.request.settimeout(30.0)
        self._reply(220, "webhook-smtp-sink ESMTP RoSGrid-E2E-Sink")
        mail_from = ""
        rcpt_to: list[str] = []
        auth_step = False

        while True:
            raw_line = self.rfile.readline(8192)
            if not raw_line:
                break
            line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
            if auth_step:
                auth_step = False
                self._reply(235, "2.7.0 Authentication successful")
                continue

            upper = line.upper()
            if upper.startswith("EHLO"):
                self.wfile.write(
                    b"250-webhook-smtp-sink\r\n"
                    b"250-SIZE 2097152\r\n"
                    b"250-8BITMIME\r\n"
                    b"250 AUTH PLAIN LOGIN\r\n"
                )
                self.wfile.flush()
            elif upper.startswith("HELO"):
                self._reply(250, "webhook-smtp-sink")
            elif upper.startswith("AUTH"):
                parts = line.split(None, 2)
                if len(parts) >= 2 and parts[1].upper() == "LOGIN" and len(parts) == 2:
                    self._reply(334, "VXNlcm5hbWU6")
                    self.rfile.readline(4096)
                    self._reply(334, "UGFzc3dvcmQ6")
                    auth_step = True
                elif len(parts) == 2 and parts[1].upper() == "PLAIN":
                    self._reply(334, "")
                    auth_step = True
                else:
                    self._reply(235, "2.7.0 Authentication successful")
            elif upper.startswith("MAIL FROM:"):
                mail_from = _extract_smtp_address(line[10:])
                rcpt_to = []
                self._reply(250, "OK")
            elif upper.startswith("RCPT TO:"):
                rcpt_to.append(_extract_smtp_address(line[8:]))
                self._reply(250, "OK")
            elif upper == "DATA":
                self._reply(354, "End data with <CR><LF>.<CR><LF>")
                data_lines: list[bytes] = []
                total_bytes = 0
                while True:
                    d_line = self.rfile.readline(65536)
                    if not d_line:
                        break
                    if d_line in (b".\r\n", b".\n"):
                        break
                    if d_line.startswith(b".."):
                        d_line = d_line[1:]
                    total_bytes += len(d_line)
                    if total_bytes <= _MAX_SMTP_DATA_BYTES:
                        data_lines.append(d_line)

                raw_msg = b"".join(data_lines)
                parsed_msg = BytesParser(policy=email.policy.default).parsebytes(raw_msg)
                assert isinstance(parsed_msg, EmailMessage)
                _record_event(
                    {
                        "id": str(uuid.uuid4()),
                        "channel": "smtp",
                        "timestamp": _now_iso(),
                        "mail_from": mail_from,
                        "rcpt_to": rcpt_to,
                        "subject": str(parsed_msg.get("Subject", "")),
                        "from_header": str(parsed_msg.get("From", "")),
                        "to_header": str(parsed_msg.get("To", "")),
                        "headers": {k.lower(): str(v) for k, v in parsed_msg.items()},
                        "body_text": _extract_email_body(parsed_msg),
                        "raw_size": len(raw_msg),
                    }
                )
                self._reply(250, "2.0.0 OK queued")
            elif upper == "RSET":
                mail_from = ""
                rcpt_to = []
                self._reply(250, "OK")
            elif upper == "NOOP":
                self._reply(250, "OK")
            elif upper == "QUIT":
                self._reply(221, "Bye")
                break
            else:
                self._reply(502, "Command not implemented")


class _ReusableThreadingTCPServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


class _ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def server_bind(self) -> None:
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        super().server_bind()


def main() -> int:
    http_host = os.environ.get("SINK_HTTP_HOST", "0.0.0.0")  # nosec B104
    http_port = int(os.environ.get("SINK_HTTP_PORT", "8095"))
    smtp_host = os.environ.get("SINK_SMTP_HOST", "0.0.0.0")  # nosec B104
    smtp_port = int(os.environ.get("SINK_SMTP_PORT", "1025"))

    http_server = _ReusableThreadingHTTPServer((http_host, http_port), _SinkHttpHandler)
    smtp_server = _ReusableThreadingTCPServer((smtp_host, smtp_port), _SinkSmtpHandler)

    stop_event = threading.Event()

    def _shutdown_handler(_signum: int, _frame: Any) -> None:
        stop_event.set()

    signal.signal(signal.SIGINT, _shutdown_handler)
    signal.signal(signal.SIGTERM, _shutdown_handler)

    http_thread = threading.Thread(target=http_server.serve_forever, name="sink-http", daemon=True)
    smtp_thread = threading.Thread(target=smtp_server.serve_forever, name="sink-smtp", daemon=True)
    http_thread.start()
    smtp_thread.start()
    print(
        f"[webhook_smtp_sink] Escuchando HTTP en {http_host}:{http_port} y SMTP en {smtp_host}:{smtp_port}",
        flush=True,
    )

    try:
        stop_event.wait()
    finally:
        http_server.shutdown()
        smtp_server.shutdown()
        http_server.server_close()
        smtp_server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
