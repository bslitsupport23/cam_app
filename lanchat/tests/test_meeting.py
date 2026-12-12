"""Meetings: host relays audio/video/screen between group members (live nodes on 127.0.0.1)."""
import os
import tempfile
import time
import unittest
from pathlib import Path

from lanchat.core import protocol as P
from lanchat.core.node import group_conv

from .test_node import A, B, C, Peer, wait

D = "8986870004"


class MeetingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.peers = []

    def tearDown(self):
        for p in self.peers:
            try:
                p.stop()
            except Exception:
                pass
        time.sleep(0.2)
        self.tmp.cleanup()

    def peer(self, mobile, name):
        p = Peer(self.base, mobile, name)
        self.peers.append(p)
        p.start()
        p.events = []
        p.media = []
        p.node.on_event = lambda k, d, p=p: p.events.append((k, d))
        p.node.meetings.on_media = lambda src, kind, data, p=p: p.media.append((src, kind, data))
        return p

    def link(self, x, y):
        x.node.connect_ip("127.0.0.1", y.node.tcp_port)
        self.assertTrue(wait(lambda: x.node.is_online(y.ident.mobile) and y.node.is_online(x.ident.mobile)))

    def invite(self, p):
        return next((d["meeting"] for k, d in p.events if k == "meeting" and d["event"] == "invite"), None)

    def setup_group(self):
        a, b, c = self.peer(A, "Asha"), self.peer(B, "Bharat"), self.peer(C, "Chitra")
        self.link(a, b)
        self.link(a, c)                         # B and C are NOT linked: everything goes via the host
        g = a.node.create_group("Team", [B, C])
        self.assertTrue(wait(lambda: b.node.group(g["id"]) and c.node.group(g["id"])))
        return a, b, c, g

    def test_group_meeting_relay(self):
        a, b, c, g = self.setup_group()
        info = a.node.meetings.start(group_conv(g["id"]))
        self.assertTrue(info["is_host"])
        self.assertTrue(wait(lambda: self.invite(b) and self.invite(c)))
        self.assertEqual(self.invite(b)["title"], "Team")
        b.node.meetings.join(info["mid"])
        c.node.meetings.join(info["mid"])
        self.assertTrue(wait(lambda: len(a.node.meetings.current.participants) == 3))
        self.assertTrue(wait(lambda: set(c.node.meetings.current.participants) == {A, B, C}))

        audio = os.urandom(1280)
        b.node.meetings.send_media("a", audio)                       # B -> host -> C
        self.assertTrue(wait(lambda: (B, "a", audio) in c.media))
        self.assertIn((B, "a", audio), a.media)                      # the host hears it too
        frame = b"\xff\xd8\xff" + os.urandom(3000)
        a.node.meetings.send_media("v", frame)                       # host camera -> everyone
        self.assertTrue(wait(lambda: (A, "v", frame) in b.media and (A, "v", frame) in c.media))
        screen = b"\xff\xd8\xff" + os.urandom(200_000)
        c.node.meetings.set_state(True, False, True)
        c.node.meetings.send_media("s", screen)
        self.assertTrue(wait(lambda: (C, "s", screen) in b.media))
        self.assertTrue(wait(lambda: b.node.meetings.current.participants[C]["screen"]))
        self.assertFalse(any(src == B for src, _, _ in b.media))     # never your own frames back

        c.node.meetings.leave()
        self.assertTrue(wait(lambda: C not in a.node.meetings.current.participants))
        self.assertTrue(wait(lambda: C not in b.node.meetings.current.participants))
        a.node.meetings.leave()                                      # host ends it for everyone
        self.assertTrue(wait(lambda: b.node.meetings.current is None))

    def test_sender_cannot_be_spoofed(self):
        a, b, c, g = self.setup_group()
        info = a.node.meetings.start(group_conv(g["id"]))
        self.assertTrue(wait(lambda: self.invite(b) and self.invite(c)))
        b.node.meetings.join(info["mid"])
        c.node.meetings.join(info["mid"])
        self.assertTrue(wait(lambda: len(a.node.meetings.current.participants) == 3))
        fake = os.urandom(1280)
        b.node._send_now(A, {"t": P.CALL_MEDIA, "mid": info["mid"], "k": "a", "d": P.b64e(fake), "src": C})
        self.assertTrue(wait(lambda: any(d == fake for _, _, d in c.media)))
        self.assertTrue(all(src == B for src, _, d in c.media if d == fake))   # stamped by the host
        # a participant cannot end the meeting or rewrite the roster for others
        b.node._send_now(A, {"t": P.CALL_END, "mid": info["mid"]})
        b.node._send_now(A, {"t": P.CALL_ROSTER, "mid": info["mid"], "participants": {}})
        time.sleep(0.5)
        self.assertIsNotNone(c.node.meetings.current)
        self.assertEqual(len(a.node.meetings.current.participants), 3)

    def test_non_member_cannot_join(self):
        a, b, c, g = self.setup_group()
        d = self.peer(D, "Dev")
        self.link(a, d)
        info = a.node.meetings.start(group_conv(g["id"]))
        time.sleep(0.5)
        self.assertIsNone(self.invite(d))                            # not invited
        d.node._send_now(A, {"t": P.CALL_JOIN, "mid": info["mid"]})  # and cannot just join
        time.sleep(0.5)
        self.assertNotIn(D, a.node.meetings.current.participants)
        d.node._send_now(B, {"t": P.CALL_INVITE, "mid": P.new_id(), "gid": g["id"], "title": "x"})
        time.sleep(0.3)                                              # D is not linked to B: nothing
        self.link(d, b)
        d.node._send_now(B, {"t": P.CALL_INVITE, "mid": P.new_id(), "gid": g["id"], "title": "fake"})
        time.sleep(0.5)
        self.assertFalse(any(k == "meeting" and dd["meeting"]["title"] == "fake" for k, dd in b.events))

    def test_host_going_offline_ends_meeting(self):
        a, b = self.peer(A, "Asha"), self.peer(B, "Bharat")
        self.link(a, b)
        info = a.node.meetings.start(B)                              # 1:1 meeting
        self.assertTrue(wait(lambda: self.invite(b)))
        b.node.meetings.join(info["mid"])
        self.assertTrue(wait(lambda: B in a.node.meetings.current.participants))
        a.node._conn_for(B).close()
        self.assertTrue(wait(lambda: b.node.meetings.current is None))
        self.assertTrue(any(k == "meeting" and d["event"] == "ended" for k, d in b.events))

    def test_oversized_and_bad_frames_dropped(self):
        a, b = self.peer(A, "Asha"), self.peer(B, "Bharat")
        self.link(a, b)
        info = a.node.meetings.start(B)
        self.assertTrue(wait(lambda: self.invite(b)))
        b.node.meetings.join(info["mid"])
        self.assertTrue(wait(lambda: B in a.node.meetings.current.participants))
        b.node._send_now(A, {"t": P.CALL_MEDIA, "mid": info["mid"], "k": "a", "d": P.b64e(os.urandom(9000))})
        b.node._send_now(A, {"t": P.CALL_MEDIA, "mid": info["mid"], "k": "x", "d": "AAAA"})
        b.node._send_now(A, {"t": P.CALL_MEDIA, "mid": info["mid"], "k": "a", "d": "!!notb64"})
        time.sleep(0.5)
        self.assertEqual(a.media, [])
        self.assertTrue(a.node.is_online(B))                         # bad media never drops the link

    def test_invite_cannot_be_hijacked(self):
        """Review #1: a member re-using the real meeting id must not redirect the joiners."""
        a, b, c, g = self.setup_group()
        self.link(b, c)
        info = a.node.meetings.start(group_conv(g["id"]))
        self.assertTrue(wait(lambda: self.invite(b)))
        c.node._send_now(B, {"t": P.CALL_INVITE, "mid": info["mid"], "gid": g["id"], "title": "Team"})
        time.sleep(0.5)
        self.assertEqual(b.node.meetings.invites[info["mid"]].host, A)
        b.node.meetings.join(info["mid"])
        self.assertTrue(wait(lambda: B in a.node.meetings.current.participants))

    def test_ended_meeting_cannot_be_joined(self):
        """Review #4: the host's end reaches invited members, so nobody joins a dead meeting."""
        a, b, c, g = self.setup_group()
        info = a.node.meetings.start(group_conv(g["id"]))
        self.assertTrue(wait(lambda: self.invite(b)))
        a.node.meetings.leave()
        self.assertTrue(wait(lambda: info["mid"] not in b.node.meetings.invites))
        with self.assertRaises(ValueError):
            b.node.meetings.join(info["mid"])
        self.assertIsNone(b.node.meetings.current)

    def test_removed_member_dropped_from_meeting(self):
        """Review #5: removing someone from the group also removes them from its meeting."""
        a, b, c, g = self.setup_group()
        info = a.node.meetings.start(group_conv(g["id"]))
        self.assertTrue(wait(lambda: self.invite(b) and self.invite(c)))
        b.node.meetings.join(info["mid"])
        c.node.meetings.join(info["mid"])
        self.assertTrue(wait(lambda: len(a.node.meetings.current.participants) == 3))
        a.node.remove_members(g["id"], [C])
        time.sleep(2.3)                                  # > MEMBER_RECHECK
        a.node.meetings.send_media("a", os.urandom(1280))
        self.assertTrue(wait(lambda: C not in a.node.meetings.current.participants))
        self.assertTrue(wait(lambda: c.node.meetings.current is None))
        self.assertIsNotNone(b.node.meetings.current)

    def test_media_rate_limited(self):
        """Review #6: one participant cannot flood the others through the host."""
        a, b, c, g = self.setup_group()
        info = a.node.meetings.start(group_conv(g["id"]))
        self.assertTrue(wait(lambda: self.invite(b) and self.invite(c)))
        b.node.meetings.join(info["mid"])
        c.node.meetings.join(info["mid"])
        self.assertTrue(wait(lambda: len(c.node.meetings.current.participants) == 3))
        for _ in range(200):
            b.node.meetings.send_media("a", os.urandom(1280))
        time.sleep(0.8)
        got = sum(1 for src, k, _ in c.media if src == B and k == "a")
        self.assertGreater(got, 0)
        self.assertLessEqual(got, 2 * 30)                # at most ~30 per second

    def test_one_meeting_at_a_time(self):
        a, b = self.peer(A, "Asha"), self.peer(B, "Bharat")
        self.link(a, b)
        a.node.meetings.start(B)
        with self.assertRaises(ValueError):
            a.node.meetings.start(B)


if __name__ == "__main__":
    unittest.main()
