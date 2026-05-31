#!/usr/bin/env python3
"""App-server lifecycle management and WebSocket JSON-RPC 2.0 protocol client."""

import json
import logging
import subprocess
import sys
import threading
import time
import websocket

log = logging.getLogger(__name__)

DEFAULT_PORT = 8080


class AppServerManager:
    """Manages the codex app-server subprocess."""

    def __init__(self, port: int = DEFAULT_PORT):
        self.port = port
        self.url = f"ws://127.0.0.1:{port}"
        self.process: subprocess.Popen | None = None
        self._log_file = None

    def start(self) -> bool:
        if self.is_running():
            return True
        self._kill_existing()
        time.sleep(0.3)
        cmd = f"cmd /c codex app-server --listen ws://127.0.0.1:{self.port}"
        try:
            import os
            log_path = os.path.join(os.environ.get("TEMP", "/tmp"), "codex-appserver.log")
            self._log_file = open(log_path, "w", encoding="utf-8")
            self.process = subprocess.Popen(
                cmd, shell=True,
                creationflags=subprocess.CREATE_NO_WINDOW,
                stdout=self._log_file, stderr=subprocess.STDOUT,
            )
            time.sleep(4)
            if self.process.poll() is not None:
                log.error("App-server exited immediately with code %d", self.process.returncode)
                return False
            log.info("App-server started on port %d (pid %d)", self.port, self.process.pid)
            return True
        except Exception as e:
            log.error("Failed to start app-server: %s", e)
            return False

    def stop(self):
        if self.process:
            try:
                self.process.terminate()
                self.process.wait(timeout=5)
            except Exception:
                try:
                    self.process.kill()
                except Exception:
                    pass
            self.process = None
        if self._log_file:
            try:
                self._log_file.close()
            except Exception:
                pass
            self._log_file = None
        log.info("App-server stopped")

    def is_running(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def health_check(self) -> bool:
        if not self.is_running():
            return False
        try:
            ws = websocket.create_connection(self.url, timeout=3, suppress_origin=True)
            ws.close()
            return True
        except Exception:
            return False

    def _kill_existing(self):
        try:
            ps = ("Get-CimInstance Win32_Process | "
                  "Where-Object { $_.CommandLine -like '*codex app-server*' } | "
                  "ForEach-Object { Stop-Process -Id $_.ProcessId -Force }")
            subprocess.run(["powershell", "-Command", ps],
                           capture_output=True, timeout=10)
        except Exception:
            pass


class AppServerClient:
    """WebSocket JSON-RPC 2.0 client for codex app-server."""

    def __init__(self, url: str = f"ws://127.0.0.1:{DEFAULT_PORT}"):
        self.url = url
        self.ws: websocket.WebSocket | None = None
        self._req_id = 0
        self._event_queue: list[dict] = []
        self._reader_thread: threading.Thread | None = None
        self._connected = False

    def connect(self) -> bool:
        try:
            self.ws = websocket.create_connection(self.url, timeout=300, suppress_origin=True)
            self._req_id = 0
            self._connected = True
            # Start background reader
            self._reader_thread = threading.Thread(target=self._reader_loop, daemon=True)
            self._reader_thread.start()
            # Initialize
            resp = self._send_request("initialize", {
                "clientInfo": {"name": "codex-desktop", "version": "2.0.0"},
                "capabilities": {"experimentalApi": True},
            })
            if resp is None or "error" in resp:
                log.error("Initialize failed: %s", resp)
                return False
            log.info("Connected to app-server")
            return True
        except Exception as e:
            log.error("Connection failed: %s", e)
            return False

    def _reader_loop(self):
        """Background thread that reads all WebSocket messages into a queue."""
        while self._connected and self.ws:
            try:
                self.ws.settimeout(1.0)
                raw = self.ws.recv()
                msg = json.loads(raw)
                self._event_queue.append(msg)
            except websocket.WebSocketTimeoutException:
                continue
            except Exception:
                if self._connected:
                    log.debug("Reader loop exiting due to error")
                break

    def _wait_for_response(self, req_id: int, timeout: float = 60) -> dict | None:
        """Wait for a response with matching id, buffering other messages."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            # Check buffered events
            for i, msg in enumerate(self._event_queue):
                if msg.get("id") == req_id:
                    self._event_queue.pop(i)
                    return msg
            remaining = deadline - time.time()
            if remaining > 0:
                time.sleep(0.05)
        return None

    def start_thread(
        self,
        model: str | None = None,
        provider: str | None = None,
        approval_policy: str = "never",
        sandbox: str = "danger-full-access",
        cwd: str | None = None,
        search: bool = False,
        ephemeral: bool = True,
    ) -> str | None:
        params: dict = {
            "ephemeral": ephemeral,
            "approvalPolicy": approval_policy,
            "sandbox": sandbox,
        }
        if model:
            if provider:
                params["model"] = f"{provider}/{model}"
                params["modelProvider"] = provider
            else:
                params["model"] = model
        if cwd:
            params["cwd"] = cwd
        if search:
            params["search"] = True

        resp = self._send_request("thread/start", params)
        if resp is None or "error" in resp:
            log.error("thread/start failed: %s", resp)
            return None
        thread_id = resp.get("result", {}).get("thread", {}).get("id", "")
        # Wait for thread/started notification
        deadline = time.time() + 10
        while time.time() < deadline:
            for i, msg in enumerate(self._event_queue):
                if msg.get("method") == "thread/started":
                    self._event_queue.pop(i)
                    log.info("Thread started: %s", thread_id)
                    return thread_id
            time.sleep(0.05)
        log.info("Thread started (no notification): %s", thread_id)
        return thread_id

    def start_turn(self, thread_id: str, input_items: list):
        self._send_request("turn/start", {
            "threadId": thread_id,
            "input": input_items,
        })

    def read_event(self, timeout: float = 60) -> dict | None:
        """Read the next event from the queue."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self._event_queue:
                return self._event_queue.pop(0)
            time.sleep(0.05)
        return None

    def close(self):
        self._connected = False
        if self.ws:
            try:
                self.ws.close()
            except Exception:
                pass
            self.ws = None

    def _next_id(self) -> int:
        self._req_id += 1
        return self._req_id

    def _send_request(self, method: str, params: dict) -> dict | None:
        if self.ws is None:
            return None
        req_id = self._next_id()
        msg = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}
        try:
            self.ws.send(json.dumps(msg))
        except Exception as e:
            log.error("send error: %s", e)
            return None
        return self._wait_for_response(req_id)
