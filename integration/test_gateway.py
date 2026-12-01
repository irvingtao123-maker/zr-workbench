from email.message import Message
import time
import unittest
from unittest.mock import patch

import gateway


class SessionTests(unittest.TestCase):
    def test_callback_returns_to_requested_project_only_on_workbench(self):
        self.assertEqual(gateway.return_to_workbench("/workbench/?cloudView=projects&project=P-31&unused=x"),
                         "/workbench/?cloudView=projects&project=P-31")
        self.assertEqual(gateway.return_to_workbench("/workbench/admin?anything=ignored"), "/workbench/admin")
        self.assertEqual(gateway.return_to_workbench("/workbench?view=projects&project=ZR-TRUST#ledger-review"),
                         "/workbench/?view=projects&project=ZR-TRUST#ledger-review")
        self.assertEqual(gateway.return_to_workbench("/workbench?view=projects#unknown"), "/workbench/?view=projects")
        self.assertEqual(gateway.return_to_workbench("/workbench/?view=project-files&file=f&etag=v1&fromTask=t&unused=x"),
                         "/workbench/?view=project-files&file=f&etag=v1&fromTask=t")
        for destination in ("https://example.org/workbench/", "//example.org/workbench/", "/workbench/login"):
            self.assertEqual(gateway.return_to_workbench(destination), "/workbench/")

    def test_only_server_session_supplies_identity_and_logout_closes_access(self):
        request = object.__new__(gateway.Workbench)
        request.headers = Message()
        request.headers["Cookie"] = gateway.COOKIE + "=demo-session"
        request.headers["X-Workbench-Actor"] = "u-creditor-01"
        request.path = gateway.PREFIX + "logout"
        request.headers["Origin"] = gateway.ORIGIN
        request.reply = lambda status, *args, **kwargs: statuses.append(status)
        statuses = []
        future = time.monotonic() + 100
        session = gateway.Session("synthetic-access", "", future, future)
        with patch.dict(gateway.sessions, {"demo-session": session}, clear=True):
            request.headers["Authorization"] = "Bearer client-supplied"
            self.assertTrue(request.authenticated())
            self.assertEqual(request.headers["Authorization"], "Bearer synthetic-access")
            request.do_POST()
            self.assertEqual(statuses.pop(), 200)
            self.assertFalse(request.authenticated())
            self.assertEqual(statuses.pop(), 401)
