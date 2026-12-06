import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.request
import urllib.error

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["KB_DB"] = os.path.join(tempfile.mkdtemp(), "test.sqlite3")
os.environ["KB_QUIET"] = "1"
os.environ.pop("ANTHROPIC_API_KEY", None)

from server.app import make_server  # noqa: E402

PW = "Passw0rd!demo"


class ApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = make_server("127.0.0.1", 0)
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def call(self, method, path, body=None, token=None):
        req = urllib.request.Request(self.base + path, method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json", **({"Authorization": "Bearer " + token} if token else {})})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def login(self, user):
        s, d = self.call("POST", "/api/login", {"username": user, "password": PW})
        self.assertEqual(s, 200)
        return d["token"]

    def test_1_auth_and_roles(self):
        self.assertEqual(self.call("POST", "/api/login", {"username": "agent1", "password": "bad"})[0], 401)
        self.assertEqual(self.call("GET", "/api/articles")[0], 401)
        agent_t = self.login("agent1")
        self.assertEqual(self.call("GET", "/api/articles", token=agent_t)[0], 200)
        self.assertEqual(self.call("GET", "/api/dashboard", token=agent_t)[0], 403)
        self.assertEqual(self.call("POST", "/api/agent/run", {}, token=agent_t)[0], 403)
        mgr = self.login("manager1")
        self.assertEqual(self.call("POST", "/api/drafts/1/approve", {}, token=mgr)[0], 403)

    def test_2_search_logs_failures(self):
        t = self.login("agent1")
        s, d = self.call("GET", "/api/search?q=refund%20policy", token=t)
        self.assertTrue(d["results"])
        s, d = self.call("GET", "/api/search?q=quantum%20teleporter", token=t)
        self.assertEqual(d["results"], [])

    def test_3_agent_to_approval_flow(self):
        mgr, sme = self.login("manager1"), self.login("sme1")
        s, dash = self.call("GET", "/api/dashboard", token=mgr)
        self.assertGreaterEqual(dash["stats"]["contradictions"], 2)
        self.assertTrue(any(g["theme"] for g in dash["gaps"]))
        s, run = self.call("POST", "/api/agent/run", {"max_drafts": 3}, token=mgr)
        self.assertEqual(s, 200)
        self.assertEqual(len(run["draft_ids"]), 3)
        # re-running must not duplicate pending drafts
        s, run2 = self.call("POST", "/api/agent/run", {"max_drafts": 3}, token=mgr)
        ids = set(run["draft_ids"]) & set(run2["draft_ids"])
        self.assertFalse(ids)
        did = run["draft_ids"][0]
        s, d = self.call("GET", f"/api/drafts/{did}", token=sme)
        self.assertTrue(any(x["t"] == "add" for x in d["diff"]))
        self.assertEqual(self.call("POST", f"/api/drafts/{did}/reject", {}, token=sme)[0], 400)  # comment required
        s, r = self.call("POST", f"/api/drafts/{did}/approve", {"comment": "ok"}, token=sme)
        self.assertEqual(s, 200)
        self.assertEqual(r["article_version"], 2)
        self.assertEqual(self.call("POST", f"/api/drafts/{did}/approve", {}, token=sme)[0], 409)
        other = run["draft_ids"][1]
        self.assertEqual(self.call("POST", f"/api/drafts/{other}/reject", {"comment": "not now"}, token=sme)[0], 200)
        s, acts = self.call("GET", "/api/activity", token=mgr)
        actions = {a["action"] for a in acts}
        self.assertTrue({"agent_run", "draft_created", "draft_approved", "draft_rejected"} <= actions)


if __name__ == "__main__":
    unittest.main()
