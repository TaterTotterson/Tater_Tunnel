from __future__ import annotations

import base64
import subprocess
import tempfile
import unittest
from email.message import Message
from http import HTTPStatus
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tater_tunnel.home_agent import HomeAgentHandler, is_local_admin_target, load_dashboard_key, resolve_access_address
from tater_tunnel.security import BrowserSessions
from tater_tunnel.vps_agent import VpsAgentError, VpsAgentHandler, VpsAgentService, VpsConfigStore, VpsControlJobs
from tater_tunnel.wireguard import KeyPair
from scripts import manage_vps_app
from tater_tunnel.config_store import ConfigStore, default_state


class SecurityHardeningTests(unittest.TestCase):
    def test_dashboard_key_guards_new_browser_sessions(self):
        with tempfile.TemporaryDirectory() as directory:
            key_path = Path(directory) / "state" / "dashboard-key"
            key = load_dashboard_key(key_path)
            self.assertEqual(key, load_dashboard_key(key_path))
            self.assertEqual(key_path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(key_path.parent.stat().st_mode & 0o777, 0o700)

            handler = object.__new__(HomeAgentHandler)
            handler.path = "/api/session"
            handler.headers = Message()
            handler.server = SimpleNamespace(browser_sessions=BrowserSessions(), dashboard_key=key)
            handler._require_local_request = lambda: True
            replies = []
            handler._send_error = lambda status, message: replies.append((status, message))
            handler._send_json = lambda payload, cookie=None: replies.append((payload, cookie))
            handler.do_GET()
            self.assertEqual(replies[0][0], HTTPStatus.UNAUTHORIZED)

            replies.clear()
            handler.headers["X-Tater-Dashboard-Key"] = key
            handler.do_GET()
            self.assertIn("csrfToken", replies[0][0])
            self.assertIn("HttpOnly", replies[0][1])

    def test_dashboard_key_rejects_symlink(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "target"
            target.write_text("x" * 60)
            key_path = Path(directory) / "state" / "dashboard-key"
            key_path.parent.mkdir()
            key_path.symlink_to(target)
            with self.assertRaises(OSError):
                load_dashboard_key(key_path)

    def test_pairing_limits_survive_restart_and_are_per_client(self):
        class Keys:
            def generate_keypair(self):
                return KeyPair(base64.b64encode(b"k" * 32).decode(), base64.b64encode(b"v" * 32).decode(), "test")

        class Runtime:
            def apply(self, state):
                return {"backend": "test"}

        with tempfile.TemporaryDirectory() as directory:
            store = VpsConfigStore(Path(directory) / "vps.json", "RIGHT-CODE")
            service = VpsAgentService(store, key_provider=Keys(), wireguard_runtime=Runtime())
            payload = {"pairingCode": "WRONG-CODE", "homeAgent": {"transport": "wireguard", "publicKey": base64.b64encode(b"h" * 32).decode()}}
            for _ in range(8):
                with self.assertRaises(VpsAgentError) as error:
                    service.claim(payload, "203.0.113.10")
                self.assertEqual(error.exception.status, HTTPStatus.FORBIDDEN)
            restarted = VpsAgentService(store, key_provider=Keys(), wireguard_runtime=Runtime())
            with self.assertRaises(VpsAgentError) as error:
                restarted.claim(payload, "203.0.113.10")
            self.assertEqual(error.exception.status, HTTPStatus.TOO_MANY_REQUESTS)
            with self.assertRaises(VpsAgentError) as error:
                restarted.claim(payload, "203.0.113.11")
            self.assertEqual(error.exception.status, HTTPStatus.FORBIDDEN)
            self.assertNotIn("pairingFailures", restarted.state())

    def test_pairing_uses_proxy_address_only_from_loopback(self):
        handler = object.__new__(VpsAgentHandler)
        handler.headers = Message()
        handler.headers["X-Forwarded-For"] = "203.0.113.10"
        handler.client_address = ("127.0.0.1", 12345)
        self.assertEqual(handler._pairing_client_address(), "203.0.113.10")
        handler.client_address = ("198.51.100.20", 12345)
        self.assertEqual(handler._pairing_client_address(), "198.51.100.20")

    def test_service_address_is_resolved_once(self):
        with patch("tater_tunnel.home_agent.socket.getaddrinfo", return_value=[(2, 1, 6, "", ("192.0.2.10", 0))]) as lookup:
            self.assertEqual(resolve_access_address("service.home"), "192.0.2.10")
        self.assertEqual(lookup.call_count, 1)
        self.assertEqual(resolve_access_address("localhost"), "127.0.0.1")
        self.assertTrue(is_local_admin_target("192.0.2.10", 4173, 4173))

    def test_forgejo_generates_password_without_process_argument(self):
        completed = subprocess.CompletedProcess([], 0, "generated random password is 'temporary-secret'\n", "")
        settings = {"adminUser": "tater", "adminEmail": "a@example.com", "hasAdmin": False}
        with patch.object(manage_vps_app, "wait_for_http"), patch.object(manage_vps_app, "run", return_value=completed) as runner:
            password = manage_vps_app.post_install("forgejo", {}, settings)
        self.assertEqual(password, "temporary-secret")
        self.assertTrue(settings["hasAdmin"])
        command = runner.call_args.args[0]
        self.assertIn("--random-password", command)
        self.assertNotIn("--password", command)
        self.assertNotIn(password, command)

    def test_forgejo_secret_is_delivered_once(self):
        jobs = VpsControlJobs(SimpleNamespace())
        jobs._jobs["job"] = {"id": "job", "status": "complete", "result": {"oneTimeSecret": "secret"}}
        self.assertEqual(jobs.get("job")["result"]["oneTimeSecret"], "secret")
        self.assertNotIn("oneTimeSecret", jobs.get("job")["result"])

    def test_existing_devices_keep_only_current_services(self):
        with tempfile.TemporaryDirectory() as directory:
            store = ConfigStore(Path(directory) / "home.json")
            state = default_state()
            state["accessRoutes"] = {"photos": {"targetHost": "127.0.0.1"}}
            state["devices"] = [{"id": "legacy-phone"}]
            saved = store.save(state)
            self.assertEqual(saved["devices"][0]["access"], {"mode": "selected", "services": ["photos"]})
            self.assertEqual(store.load()["devices"][0]["access"]["services"], ["photos"])

    def test_compose_images_are_pinned_to_pulled_digests(self):
        config = {"services": {"forgejo": {"image": "codeberg.org/forgejo/forgejo:17.0.2"}}}
        digest = "codeberg.org/forgejo/forgejo@sha256:" + "a" * 64
        completed = subprocess.CompletedProcess([], 0, f'["{digest}"]', "")
        with patch.object(manage_vps_app, "run", return_value=completed):
            manage_vps_app.pin_compose_images(config)
        self.assertEqual(config["services"]["forgejo"]["image"], digest)


if __name__ == "__main__":
    unittest.main()
