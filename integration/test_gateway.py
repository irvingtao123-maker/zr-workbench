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

    def test_parallel_project_login_preserves_session_on_cancel_and_different_subject(self):
        from http.cookies import SimpleCookie
        from urllib.parse import parse_qs, urlsplit
        req = object.__new__(gateway.Workbench)
        jar = {gateway.COOKIE: "existing"}
        req.cookies = lambda: jar
        replies = []
        req.reply = lambda status, *args, **kw: replies.append((status, kw))
        deadline = time.monotonic() + 500
        old = gateway.Session("fake", "", deadline, deadline, owner="same")
        dest = "/workbench/?view=project-files&project=ZR-TRUST"
        def start():
            req.authorize({"sso":["1"],"return":[dest]})
            status, reply = replies.pop()
            self.assertEqual(status, 303)
            self.assertEqual(len(reply["cookies"]), 1)
            jar.update({k:v.value for k,v in SimpleCookie(reply["cookies"][0]).items()})
            args = parse_qs(urlsplit(reply["location"]).query)
            self.assertNotIn("prompt", args)
            return args["state"]
        with patch.dict(gateway.sessions, {"existing":old},clear=True), patch.dict(gateway.pending,{},clear=True), \
             patch("gateway.tokens",return_value={"access_token":"fake"}), patch("gateway.Cloud") as cloud, \
             patch.dict(gateway.online,{},clear=True),patch.dict(gateway.due_discovery,{},clear=True), \
             patch("gateway.grant_file") as grant,patch("gateway.wake"):
            grant.return_value.exists.return_value=False
            a,b,c = start(),start(),start()
            self.assertEqual(len(jar),4)
            req.callback({"state":b, "error":["access_denied"]})
            self.assertEqual(replies.pop()[0],303)
            self.assertIs(gateway.sessions["existing"],old)
            cloud.return_value.identity.return_value={"id":"other"}
            req.callback({"state":a, "code":["test"]})
            self.assertEqual(replies.pop()[0],409)
            self.assertIs(gateway.sessions["existing"],old)
            cloud.return_value.identity.return_value={"id":"same"}
            req.callback({"state":c, "code":["test"]})
            status,reply=replies.pop()
            self.assertEqual(status,303)
            self.assertEqual(reply["location"],dest)
            self.assertNotIn("existing",gateway.sessions)
            self.assertEqual(len(gateway.sessions),1)
            req.callback({"state":c, "code":["test"]})
            self.assertEqual(replies.pop()[0],400)

    def test_logout_cancels_sso_in_flight_and_keeps_other_browsers_pending(self):
        from http.cookies import SimpleCookie
        from urllib.parse import parse_qs, urlsplit
        req = object.__new__(gateway.Workbench)
        req.headers = Message()
        req.headers["Origin"]=gateway.ORIGIN
        req.path=gateway.PREFIX+"logout"
        jar={}
        req.cookies=lambda:jar
        replies=[]
        req.reply=lambda status,*args,**kw: replies.append((status,kw))
        def exchange(_):
            req.do_POST()
            return {"access_token":"stub"}
        with patch.dict(gateway.sessions,{},clear=True),patch.dict(gateway.pending,{"other":(time.monotonic()+100,)},clear=True), \
             patch("gateway.tokens",side_effect=exchange),patch("gateway.Cloud") as cloud:
            for i in range(2):
                req.authorize({"sso":["1"],"return":["/workbench/?view=project-files&project=ZR-TRUST"]})
                _,reply=replies.pop()
                jar.update({k:v.value for k,v in SimpleCookie(reply["cookies"][0]).items()})
            cloud.return_value.identity.return_value={"id":"same"}
            state=parse_qs(urlsplit(reply["location"]).query)["state"]
            req.callback({"state":state,"code":["stub"]})
            self.assertEqual([status for status,_ in replies],[200,400])
            self.assertEqual(set(gateway.pending),{"other"})
            self.assertFalse(gateway.sessions)
