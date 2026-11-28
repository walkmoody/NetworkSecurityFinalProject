"""Login system tests: first-run setup, password storage, sessions, and attacks against them."""

import ast
import json
import os
import shutil
import socket
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QUIZ_LLM", "mock")

from fastapi.testclient import TestClient  # noqa: E402

import backend.app as app_module  # noqa: E402
from backend import auth, reset  # noqa: E402
from .helpers import LOCAL_URL, TEST_PASSWORD, TEST_USER, auth_sandbox, signed_in_client  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
PROTECTED = [("get", "/api/health"), ("get", "/api/courses"), ("post", "/api/quiz"),
             ("post", "/api/quiz/x/submit"), ("post", "/api/quiz/x/retry"), ("post", "/api/tutor/ask")]


class AuthTestCase(unittest.TestCase):
    def setUp(self):
        sandbox = auth_sandbox()
        self.auth_dir = sandbox.__enter__()
        self.addCleanup(sandbox.__exit__, None, None, None)

    def anonymous(self):
        return TestClient(app_module.app, base_url=LOCAL_URL)

    def login(self, client, username=TEST_USER, password=TEST_PASSWORD):
        return client.post("/api/auth/login", json={"username": username, "password": password})


class FirstRunTests(AuthTestCase):
    def test_status_before_setup(self):
        self.assertEqual(self.anonymous().get("/api/auth/status").json(),
                         {"configured": False, "authenticated": False, "username": None})

    def test_setup_creates_account_and_signs_in(self):
        client = self.anonymous()
        response = client.post("/api/auth/setup", json={"username": TEST_USER, "password": TEST_PASSWORD})
        self.assertEqual(response.status_code, 201)
        cookie = response.headers["set-cookie"].lower()
        for part in ("tutor_session=", "httponly", "samesite=strict", "path=/api"):
            self.assertIn(part, cookie)
        self.assertNotIn("max-age", cookie)
        self.assertEqual(client.get("/api/auth/status").json(),
                         {"configured": True, "authenticated": True, "username": TEST_USER})

    def test_second_setup_cannot_take_over_the_account(self):
        signed_in_client()
        before = auth.credentials_file().read_bytes()
        response = self.anonymous().post("/api/auth/setup", json={"username": "attacker", "password": "an0ther-long-pass"})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(auth.credentials_file().read_bytes(), before)

    def test_damaged_credentials_file_is_never_overwritten(self):
        self.auth_dir.mkdir()
        auth.credentials_file().write_text("not json")
        client = self.anonymous()
        self.assertEqual(client.post("/api/auth/setup", json={"username": "attacker", "password": "an0ther-long-pass"}).status_code, 409)
        self.assertEqual(self.login(client).status_code, 401)
        self.assertEqual(auth.credentials_file().read_text(), "not json")

    def test_login_before_setup_is_refused(self):
        self.assertEqual(self.login(self.anonymous()).status_code, 409)

    def test_weak_or_invalid_credentials_are_rejected(self):
        cases = [
            (TEST_USER, "short-pw"),                   # under 12 characters
            (TEST_USER, "x" * 129),                    # over 128 characters
            (TEST_USER, "my-student-password"),        # contains the username
            (TEST_USER, "password1234"),               # common password
            (TEST_USER, "abababababab"),               # too few distinct characters
            ("ab", TEST_PASSWORD),                     # username too short
            ("../../etc", TEST_PASSWORD),              # path characters
            ("<script>x</script>", TEST_PASSWORD),     # markup
            ("a" * 33, TEST_PASSWORD),                 # username too long
        ]
        client = self.anonymous()
        for username, password in cases:
            with self.subTest(username=username, password=password):
                response = client.post("/api/auth/setup", json={"username": username, "password": password})
                self.assertEqual(response.status_code, 400)
                self.assertNotIn(password, response.text)
        self.assertFalse(auth.is_configured())


class PasswordStorageTests(AuthTestCase):
    def test_file_holds_only_a_salted_hash_with_owner_only_permissions(self):
        signed_in_client()
        path = auth.credentials_file()
        raw = path.read_text()
        self.assertNotIn(TEST_PASSWORD, raw)
        record = json.loads(raw)
        self.assertEqual(set(record), {"version", "username", "account_id", "kdf", "scrypt", "salt", "hash", "created_at"})
        self.assertEqual(record["kdf"], "scrypt")
        self.assertEqual(len(bytes.fromhex(record["salt"])), 16)
        self.assertEqual(len(bytes.fromhex(record["hash"])), 64)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)

    def test_same_password_gives_a_different_hash_each_time(self):
        signed_in_client()
        first = json.loads(auth.credentials_file().read_text())
        shutil.rmtree(self.auth_dir)
        signed_in_client()
        second = json.loads(auth.credentials_file().read_text())
        self.assertNotEqual(first["salt"], second["salt"])
        self.assertNotEqual(first["hash"], second["hash"])

    def test_unicode_passwords_are_normalized(self):
        auth.create_account(TEST_USER, "café-is-open-late")          # é as one code point
        record = auth.load_credentials()
        self.assertTrue(auth.check_password("café-is-open-late", record))  # e + combining accent

    def test_wrong_username_costs_the_same_hash_as_wrong_password(self):
        signed_in_client()
        with patch.object(auth, "_hash", wraps=auth._hash) as hashed:
            auth.verify_login("nobody", TEST_PASSWORD)
            auth.verify_login(TEST_USER, "wrong-password-123")
        self.assertEqual(hashed.call_count, 2)


class ProductionParameterTests(unittest.TestCase):
    def test_scrypt_uses_owasp_parameters_and_fits_in_maxmem(self):
        self.assertEqual(auth.SCRYPT_PARAMS, {"n": 2**17, "r": 8, "p": 1})
        digest = auth._hash(TEST_PASSWORD, b"0" * 16, auth.SCRYPT_PARAMS)  # raises if maxmem is too low
        self.assertEqual(len(digest), 64)


class LoginTests(AuthTestCase):
    def setUp(self):
        super().setUp()
        signed_in_client()

    def test_correct_credentials_sign_in(self):
        response = self.login(self.anonymous())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["username"], TEST_USER)

    def test_wrong_username_and_wrong_password_look_identical(self):
        wrong_user = self.login(self.anonymous(), username="admin")
        wrong_pass = self.login(self.anonymous(), password="not-the-password")
        self.assertEqual((wrong_user.status_code, wrong_user.json()), (wrong_pass.status_code, wrong_pass.json()))
        self.assertEqual(wrong_user.status_code, 401)
        self.assertNotIn("set-cookie", wrong_user.headers)

    def test_username_is_case_sensitive_and_not_trimmed(self):
        for username in (TEST_USER.upper(), f" {TEST_USER}", f"{TEST_USER}\x00"):
            self.assertEqual(self.login(self.anonymous(), username=username).status_code, 401)

    def test_brute_force_is_locked_out(self):
        client = self.anonymous()
        for i in range(auth.FREE_FAILURES):
            self.assertEqual(self.login(client, password=f"guess-number-{i}").status_code, 401)
        locked = self.login(client)  # even the right password is refused while locked
        self.assertEqual(locked.status_code, 429)
        self.assertGreater(int(locked.headers["Retry-After"]), 0)
        # Once the lock expires, the right password works and the counter resets.
        app_module.throttle.locked_until = 0
        self.assertEqual(self.login(client).status_code, 200)
        self.assertEqual(app_module.throttle.failures, 0)

    def test_lockout_grows_and_is_capped(self):
        throttle = auth.LoginThrottle()
        delays = []
        with patch.object(auth.time, "monotonic", return_value=0.0):
            for _ in range(auth.FREE_FAILURES + 10):
                throttle.failed()
                delays.append(throttle.locked_until)
        self.assertEqual(delays[auth.FREE_FAILURES - 2], 0)          # first failures are free
        self.assertEqual(delays[auth.FREE_FAILURES - 1], auth.BASE_LOCKOUT)
        self.assertEqual(delays[auth.FREE_FAILURES], 2 * auth.BASE_LOCKOUT)
        self.assertEqual(delays[-1], auth.MAX_LOCKOUT)

    def test_huge_or_wrong_type_inputs_are_rejected_safely(self):
        client = self.anonymous()
        for body in ({"username": TEST_USER, "password": "x" * 1_000_000},
                     {"username": TEST_USER, "password": 12345},
                     {"username": [TEST_USER], "password": TEST_PASSWORD},
                     {"username": TEST_USER, "password": None}):
            with self.subTest(body=str(body)[:60]):
                self.assertIn(client.post("/api/auth/login", json=body).status_code, (401, 422))

    def test_validation_errors_do_not_echo_the_password(self):
        response = self.anonymous().post("/api/auth/login", json={"password": "Top-Secret-Value-42"})
        self.assertEqual(response.status_code, 422)
        self.assertNotIn("Top-Secret-Value-42", response.text)


class SessionTests(AuthTestCase):
    def setUp(self):
        super().setUp()
        self.client = signed_in_client()

    def test_every_endpoint_requires_a_session(self):
        for client in (self.anonymous(), self.forged_client()):
            for method, path in PROTECTED:
                with self.subTest(path=path):
                    kwargs = {"json": {}} if method == "post" else {}
                    self.assertEqual(getattr(client, method)(path, **kwargs).status_code, 401)

    def forged_client(self):
        client = self.anonymous()
        client.cookies.set("tutor_session", "A" * 43, domain="127.0.0.1", path="/api")
        return client

    def test_signed_in_session_reaches_protected_endpoints(self):
        self.assertEqual(self.client.get("/api/health").status_code, 200)

    def test_logout_revokes_the_token_on_the_server(self):
        token = self.client.cookies.get("tutor_session")
        self.assertEqual(self.client.post("/api/auth/logout").status_code, 204)
        replay = self.anonymous()
        replay.cookies.set("tutor_session", token, domain="127.0.0.1", path="/api")
        self.assertEqual(replay.get("/api/health").status_code, 401)

    def test_sign_in_issues_a_new_token(self):
        old = self.client.cookies.get("tutor_session")
        self.assertEqual(self.login(self.client).status_code, 200)
        new = self.client.cookies.get("tutor_session")
        self.assertNotEqual(old, new)
        replay = self.anonymous()
        replay.cookies.set("tutor_session", old, domain="127.0.0.1", path="/api")
        self.assertEqual(replay.get("/api/health").status_code, 401)

    def test_idle_and_absolute_timeouts(self):
        now = auth.time.monotonic()
        with patch.object(auth.time, "monotonic", return_value=now + auth.IDLE_TIMEOUT + 1):
            self.assertEqual(self.client.get("/api/health").status_code, 401)
        client = signed_in_client(create_account=False)
        session = next(iter(app_module.sessions._sessions.values()))
        session.created -= auth.ABSOLUTE_TIMEOUT + 1
        self.assertEqual(client.get("/api/health").status_code, 401)

    def test_deleting_the_account_ends_live_sessions(self):
        shutil.rmtree(self.auth_dir)
        self.assertEqual(self.client.get("/api/health").status_code, 401)

    def test_a_new_account_does_not_accept_old_sessions(self):
        shutil.rmtree(self.auth_dir)
        auth.create_account(TEST_USER, TEST_PASSWORD)  # same name and password, new account ID
        self.assertEqual(self.client.get("/api/health").status_code, 401)


class BrowserAttackTests(AuthTestCase):
    def setUp(self):
        super().setUp()
        self.client = signed_in_client()

    def test_cross_site_posts_are_refused(self):
        for origin in ("https://evil.example", "http://127.0.0.1.evil.example", "null"):
            with self.subTest(origin=origin):
                response = self.anonymous().post("/api/auth/login", headers={"Origin": origin},
                                                 json={"username": TEST_USER, "password": TEST_PASSWORD})
                self.assertEqual(response.status_code, 403)
                self.assertNotIn("set-cookie", response.headers)
        self.assertEqual(self.client.post("/api/auth/logout", headers={"Origin": "https://evil.example"}).status_code, 403)
        self.assertEqual(self.client.get("/api/health").status_code, 200)  # still signed in

    def test_local_vite_origin_is_allowed(self):
        response = self.anonymous().post("/api/auth/login", headers={"Origin": "http://localhost:5173"},
                                         json={"username": TEST_USER, "password": TEST_PASSWORD})
        self.assertEqual(response.status_code, 200)

    def test_form_posts_without_json_are_not_processed(self):
        # An HTML form can send text/plain without a CORS preflight; it must not be parsed as JSON.
        body = json.dumps({"username": TEST_USER, "password": TEST_PASSWORD})
        response = self.anonymous().post("/api/auth/login", content=body, headers={"Content-Type": "text/plain"})
        self.assertEqual(response.status_code, 422)

    def test_dns_rebinding_host_is_refused(self):
        client = TestClient(app_module.app, base_url="http://attacker.example:8000")
        self.assertEqual(client.get("/api/auth/status").status_code, 400)

    def test_security_headers(self):
        headers = self.client.get("/api/auth/status").headers
        self.assertEqual(headers["cache-control"], "no-store")
        self.assertEqual(headers["x-frame-options"], "DENY")
        self.assertEqual(headers["x-content-type-options"], "nosniff")

    def test_no_cors_headers_are_granted(self):
        response = self.anonymous().options("/api/auth/login", headers={
            "Origin": "https://evil.example", "Access-Control-Request-Method": "POST"})
        self.assertNotIn("access-control-allow-origin", response.headers)

    def test_api_docs_are_disabled(self):
        for path in ("/docs", "/redoc", "/openapi.json"):
            self.assertEqual(self.client.get(path).status_code, 404)


class ResetTests(AuthTestCase):
    def setUp(self):
        super().setUp()
        signed_in_client()
        self.db = Path(tempfile.mkdtemp()) / "vector_db"
        self.db.mkdir()
        (self.db / "chroma.sqlite3").write_text("db")
        self.addCleanup(shutil.rmtree, self.db.parent, True)
        for target, name, value in ((reset, "DB_PATH", self.db), (reset.time, "sleep", lambda _: None),
                                    (reset, "backend_running", lambda: False),
                                    (reset.sys.stdin, "isatty", lambda: True)):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.output = []

    def run_reset(self, *passwords):
        answers = iter(passwords)
        return reset.reset(read_password=lambda _: next(answers), out=self.output.append)

    def test_correct_password_clears_account_and_database(self):
        self.assertEqual(self.run_reset(TEST_PASSWORD), 0)
        self.assertFalse(self.db.exists())
        self.assertFalse(self.auth_dir.exists())
        self.assertFalse(auth.is_configured())
        status = TestClient(app_module.app, base_url=LOCAL_URL).get("/api/auth/status").json()
        self.assertFalse(status["configured"])  # the web app asks for a new account

    def test_wrong_passwords_delete_nothing(self):
        self.assertEqual(self.run_reset("nope-1-wrong", "nope-2-wrong", "nope-3-wrong"), 1)
        self.assertTrue(self.db.exists())
        self.assertTrue(auth.is_configured())
        self.assertIn("Too many incorrect passwords. Nothing was deleted.", self.output)

    def test_username_is_not_accepted_as_the_password(self):
        self.assertEqual(self.run_reset(TEST_USER, "", TEST_PASSWORD.upper()), 1)
        self.assertTrue(self.db.exists())

    def test_ctrl_c_cancels(self):
        def interrupt(_):
            raise KeyboardInterrupt
        self.assertEqual(reset.reset(read_password=interrupt, out=self.output.append), 1)
        self.assertTrue(self.db.exists())

    def test_refuses_without_a_terminal(self):
        with patch.object(reset.sys.stdin, "isatty", lambda: False):
            self.assertEqual(self.run_reset(TEST_PASSWORD), 1)
        self.assertTrue(auth.is_configured())

    def test_refuses_while_backend_is_running(self):
        with patch.object(reset, "backend_running", lambda: True):
            self.assertEqual(self.run_reset(TEST_PASSWORD), 1)
        self.assertTrue(self.db.exists())

    def test_nothing_to_reset_without_an_account(self):
        shutil.rmtree(self.auth_dir)
        self.assertEqual(self.run_reset(TEST_PASSWORD), 1)
        self.assertTrue(self.db.exists())


class NoNetworkTests(AuthTestCase):
    """The login system must not open any connection that leaves this machine."""

    def test_auth_flow_and_reset_make_no_outbound_connections(self):
        attempts = []
        real_connect = socket.socket.connect

        def guarded_connect(sock, address):
            attempts.append(address)
            host = address[0] if isinstance(address, tuple) else address
            if host not in ("127.0.0.1", "::1", "localhost"):
                raise AssertionError(f"outbound connection to {address}")
            return real_connect(sock, address)

        def no_dns(host, *args, **kwargs):
            if host not in ("127.0.0.1", "::1", "localhost"):
                raise AssertionError(f"DNS lookup for {host}")
            return real_getaddrinfo(host, *args, **kwargs)

        real_getaddrinfo = socket.getaddrinfo
        db = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, db, True)
        with patch.object(socket.socket, "connect", guarded_connect), \
                patch.object(socket, "getaddrinfo", no_dns), \
                patch.object(reset, "DB_PATH", db / "vector_db"), \
                patch.object(reset.sys.stdin, "isatty", lambda: True):
            client = signed_in_client()
            client.post("/api/auth/logout")
            self.login(client, password="wrong-password-xyz")
            self.login(client)
            client.get("/api/auth/status")
            reset.reset(read_password=lambda _: TEST_PASSWORD, out=lambda *_: None)
        # The only connection is reset's check for a running backend on 127.0.0.1:8000.
        self.assertTrue(all(a[0] == "127.0.0.1" for a in attempts), attempts)

    def test_auth_modules_import_no_network_libraries(self):
        banned = {"urllib", "http", "requests", "httpx", "aiohttp", "smtplib", "ftplib", "ssl"}
        for name in ("auth.py", "reset.py"):
            tree = ast.parse((REPO / "backend" / name).read_text())
            imported = {alias.name.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.Import)
                        for alias in node.names}
            imported |= {node.module.split(".")[0] for node in ast.walk(tree)
                         if isinstance(node, ast.ImportFrom) and node.module}
            self.assertFalse(imported & banned, (name, imported & banned))


class GitIgnoreTests(unittest.TestCase):
    def test_credentials_are_git_ignored(self):
        if shutil.which("git") is None or not (REPO / ".git").exists():
            self.skipTest("git repository not available")
        result = subprocess.run(["git", "check-ignore", "-q", "local_auth/credentials.json"], cwd=REPO)
        self.assertEqual(result.returncode, 0)
        tracked = subprocess.run(["git", "ls-files", "local_auth"], cwd=REPO, capture_output=True, text=True)
        self.assertEqual(tracked.stdout, "")


if __name__ == "__main__":
    unittest.main()
