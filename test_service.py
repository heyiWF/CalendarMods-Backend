import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

import service


class CatalogTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "themes.db"
        service.initialize(self.db)
        self.api = service.api(self.db)
        self.m = json.loads(Path("examples/theme.json").read_text(encoding="utf-8"))

    def request(self, path="/v1/catalog", tag="", method="GET"):
        def start(status, headers):
            self.status = int(status[:3])
            self.headers = dict(headers)
        return b"".join(self.api(dict(PATH_INFO=path, REQUEST_METHOD=method, HTTP_IF_NONE_MATCH=tag), start))

    def test_details(self):
        service.publish(self.db, self.m, description="A short story")
        data = json.loads(self.request("/v2/catalog"))
        tag = self.headers["ETag"]
        self.assertEqual(data["schemaVersion"], 2)
        info = data["items"][0]["details"]
        self.assertEqual(info["description"], "A short story")
        self.assertEqual(info["fonts"], 0)
        self.assertGreater(info["bytes"], 0)
        self.assertNotIn("details", json.loads(self.request())["items"][0])
        self.assertNotEqual(tag, self.headers["ETag"])
        self.request("/v2/catalog", tag)
        self.assertEqual(self.status, 304)

    def test_font_shelf(self):
        self.assertEqual(json.loads(self.request("/v1/fonts"))["items"], [])
        # Minimal table directory for the transport layer. The console also parses the glyph map.
        data = b"OTTO\x00\x03" + bytes(6) + b"".join(
            tag + bytes(4) + bytes.fromhex("0000003c00000001") for tag in (b"head", b"cmap", b"name")) + b"x"
        for bad in (b"bad", data[:-1], data+b"x"*17*1024*1024):
            with self.assertRaises(ValueError):
                service.publish_font(self.db, bad, "Demo", "Test", "SIL OFL")
        digest = service.publish_font(self.db, data, "Demo", "Test", "SIL OFL")
        self.assertEqual(json.loads(self.request("/v1/fonts"))["items"][0]["sha256"], digest)
        etag = self.headers["ETag"]
        self.request("/v1/fonts", etag)
        self.assertEqual(self.status, 304)
        service.font_visibility(self.db, digest, False, 1)
        self.assertEqual(json.loads(self.request("/v1/fonts", etag))["items"], [])
        self.assertEqual(self.request("/v1/assets/"+digest), data)
        with self.assertRaises(ValueError):
            service.font_visibility(self.db, digest, True, 1)
        service.font_visibility(self.db, digest, True, 2)
        self.assertEqual(json.loads(self.request("/v1/fonts"))["items"][0]["revision"], 3)
        self.assertEqual(json.loads(self.request())["revision"], 0)

    def test_release_update_and_withdraw(self):
        self.assertEqual(json.loads(self.request())["items"], [])
        self.assertEqual(service.publish(self.db, self.m), 1)
        self.assertEqual(json.loads(self.request())["items"][0]["manifest"], self.m)
        etag = self.headers["ETag"]
        self.assertEqual(self.request(tag=etag), b"")
        self.assertEqual(self.status, 304)
        self.assertEqual(service.publish(self.db, dict(self.m, version=2)), 2)
        self.assertEqual(json.loads(self.request(tag=etag))["revision"], 2)
        service.visibility(self.db, self.m["id"], False)
        self.assertFalse(json.loads(self.request())["items"][0]["listed"])
        service.visibility(self.db, self.m["id"], True)
        self.assertTrue(json.loads(self.request())["items"][0]["listed"])

    def test_design_requires_a_listed_current_release(self):
        key = self.m["id"]
        route = f"/v1/designs/{key}/1"
        service.publish(self.db, self.m)
        self.request(route)
        self.assertEqual(self.status, 404)
        body = service.encode({"schema": 1, "layers": [], "resources": {}})
        with service.closing(sqlite3.connect(self.db)) as db, db:
            db.execute("INSERT INTO design_releases VALUES(?,1,?)", (key, body))
        self.assertEqual(self.request(route), body)
        tag = self.headers["ETag"]
        self.assertEqual(self.request(route, tag), b"")
        self.assertEqual(self.status, 304)
        self.assertEqual(self.request(route, method="HEAD"), b"")
        self.assertEqual(self.headers["Content-Length"], str(len(body)))
        service.visibility(self.db, key, False)
        self.request(route, tag)
        self.assertEqual(self.status, 404)
        service.visibility(self.db, key, True)
        self.assertEqual(self.request(route), body)
        service.publish(self.db, dict(self.m, version=2))
        self.request(route)
        self.assertEqual(self.status, 404)

    def test_all_examples(self):
        for path in Path("examples").glob("*.json"):
            service.publish(self.db, json.loads(path.read_text(encoding="utf-8")))

    def test_invalid_writes_never_replace_catalog(self):
        service.publish(self.db, self.m)
        original = self.request()
        for changes in [{}, {"id": "local.builtin"}, {"version": True}, {"id": "../escape"},
                        {"version": 2, "renderer": "js"}, {"script": "anything"}, {"title": "\n"}]:
            with self.assertRaises(ValueError):
                service.publish(self.db, dict(self.m, **changes))
            self.assertEqual(self.request(), original)
        with self.assertRaises(ValueError):
            service.publish(self.db, dict(self.m, version=2), {"extra": b"x"})
        self.assertEqual(self.request(), original)

    def test_transaction_rolls_back(self):
        from unittest.mock import patch
        with patch.object(service, "snapshot", side_effect=ValueError):
            with self.assertRaises(ValueError):
                service.publish(self.db, self.m)
        self.assertEqual(service.publish(self.db, self.m), 1)
        with service.closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM releases").fetchone()[0], 1)

    def test_read_only(self):
        self.request(method="POST")
        self.assertEqual(self.status, 405)
        self.request("/v1/assets/../db")
        self.assertEqual(self.status, 404)
        self.assertEqual(self.request(method="HEAD"), b"")
        self.assertEqual(self.status, 200)

    def test_assets(self):
        import base64
        import hashlib
        png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")
        m = dict(self.m, imageAsset=True)
        with self.assertRaises(ValueError):
            service.publish(self.db, m)
        service.publish(self.db, m, {"image": png})
        asset = json.loads(self.request())["items"][0]["assets"]["image"]
        self.assertEqual(asset, dict(sha256=hashlib.sha256(png).hexdigest(), size=len(png)))
        self.assertEqual(self.request("/v1/assets/" + asset["sha256"]), png)
        for defaults in [dict(interactive=1), dict(festive=True), dict(font="missing")]:
            with self.assertRaises(ValueError):
                service.publish(self.db, dict(self.m, version=2, defaults=defaults))

    def test_outer_rollback(self):
        with service.closing(sqlite3.connect(self.db)) as db:
            db.execute("BEGIN IMMEDIATE")
            service.publish(db, self.m)
            db.rollback()
        self.assertEqual(json.loads(self.request())["revision"], 0)
