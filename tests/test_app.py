import io
import os
import shutil
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from app import config, main
from app.db import init_db


def make_test_image(fmt: str = "PNG", size=(120, 90), color=(40, 120, 220), with_exif: bool = False) -> bytes:
    buf = io.BytesIO()
    img = Image.new("RGB", size, color=color)
    save_kwargs = {}
    if with_exif and fmt == "JPEG":
        exif = Image.Exif()
        exif[0x010F] = "TestPhoneCamera"  # Make
        exif[0x010E] = "Private GPS Location Note"  # ImageDescription
        save_kwargs["exif"] = exif.tobytes()
    img.save(buf, format=fmt, **save_kwargs)
    return buf.getvalue()


class VisitorSlideshowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="slideshow_test_"))
        self.db_path = self.tmp_dir / "test.db"
        self.upload_dir = self.tmp_dir / "uploads"
        self.upload_dir.mkdir(parents=True, exist_ok=True)

        # Point app settings to isolated temp paths for each test
        self.orig_settings = main.settings
        test_settings = config.Settings(
            database_path=self.db_path,
            upload_dir=self.upload_dir,
            max_file_size_mb=1,
            max_files_per_upload=3,
            slide_duration_seconds=5,
            secret_salt="test-salt",
            admin_token="test-admin",
        )
        main.settings = test_settings
        init_db(self.db_path)
        self.client = TestClient(main.app)

    def tearDown(self) -> None:
        main.settings = self.orig_settings
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_pages_and_health(self) -> None:
        self.assertEqual(self.client.get("/health").status_code, 200)
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertEqual(self.client.get("/display").status_code, 200)

    def test_rejects_missing_consent(self) -> None:
        img = make_test_image("PNG")
        res = self.client.post(
            "/api/upload",
            data={"name": "Aarav", "consent": "false"},
            files=[("files", ("photo.png", img, "image/png"))],
        )
        self.assertEqual(res.status_code, 400)
        self.assertIn("consent", res.json()["detail"].lower())

    def test_rejects_spoofed_non_image_and_oversized_file(self) -> None:
        # Fake .jpg containing plain text
        res_fake = self.client.post(
            "/api/upload",
            data={"name": "Maya", "consent": "true"},
            files=[("files", ("not_really.jpg", b"hello this is not an image", "image/jpeg"))],
        )
        self.assertEqual(res_fake.status_code, 400)

        # Oversized (> 1 MB limit in test settings)
        big_payload = b"\x00" * (1024 * 1024 + 512)
        res_big = self.client.post(
            "/api/upload",
            data={"name": "Maya", "consent": "true"},
            files=[("files", ("huge.png", big_payload, "image/png"))],
        )
        self.assertEqual(res_big.status_code, 413)

    def test_rejects_too_many_files(self) -> None:
        img = make_test_image("PNG")
        files = [("files", (f"p{i}.png", img, "image/png")) for i in range(4)]
        res = self.client.post(
            "/api/upload",
            data={"name": "Rohan", "consent": "true"},
            files=files,
        )
        self.assertEqual(res.status_code, 400)

    def test_strips_exif_metadata_on_upload(self) -> None:
        jpg_with_exif = make_test_image("JPEG", with_exif=True)
        res = self.client.post(
            "/api/upload",
            data={"name": "Neha", "consent": "true"},
            files=[("files", ("phone.jpg", jpg_with_exif, "image/jpeg"))],
        )
        self.assertEqual(res.status_code, 201)
        saved_name = res.json()["photos"][0]["filename"]
        saved_path = self.upload_dir / saved_name
        with Image.open(saved_path) as saved_img:
            self.assertEqual(len(saved_img.getexif()), 0)

    def test_returning_visitor_replays_previous_photos_and_avoids_name_collision(self) -> None:
        img1 = make_test_image("PNG", color=(255, 0, 0))
        img2 = make_test_image("PNG", color=(0, 255, 0))
        img3 = make_test_image("PNG", color=(0, 0, 255))

        # Visit 1: Alex with PIN 1234
        r1 = self.client.post(
            "/api/upload",
            data={"name": "Alex", "pin_or_email": "1234", "consent": "true"},
            files=[("files", ("v1.png", img1, "image/png"))],
        )
        self.assertEqual(r1.status_code, 201)
        self.assertFalse(r1.json()["is_returning"])

        # Drain queue from visit 1
        s1 = self.client.get("/api/slideshow/next").json()
        self.assertEqual(s1["mode"], "queue")
        self.assertFalse(s1["is_returning_replay"])

        # Different Alex (PIN 9999) should NOT merge with first Alex
        r_other = self.client.post(
            "/api/upload",
            data={"name": "Alex", "pin_or_email": "9999", "consent": "true"},
            files=[("files", ("other.png", img2, "image/png"))],
        )
        self.assertEqual(r_other.status_code, 201)
        self.assertFalse(r_other.json()["is_returning"])
        self.client.get("/api/slideshow/next")  # drain other Alex's slide

        # Visit 2: Original Alex returns with same name + PIN 1234
        lookup = self.client.post(
            "/api/visitors/lookup",
            data={"name": "  alex ", "pin_or_email": "1234"},
        ).json()
        self.assertTrue(lookup["returning"])
        self.assertEqual(lookup["previous_photo_count"], 1)

        r2 = self.client.post(
            "/api/upload",
            data={"name": "alex", "pin_or_email": "1234", "consent": "true"},
            files=[("files", ("v2.png", img3, "image/png"))],
        )
        self.assertEqual(r2.status_code, 201)
        body2 = r2.json()
        self.assertTrue(body2["is_returning"])
        self.assertEqual(body2["uploaded_count"], 1)
        self.assertEqual(body2["previous_photos_queued"], 1)

        # Next two slides should be the new upload followed by the previous visit replay
        q_new = self.client.get("/api/slideshow/next").json()
        q_replay = self.client.get("/api/slideshow/next").json()
        self.assertEqual(q_new["mode"], "queue")
        self.assertFalse(q_new["is_returning_replay"])
        self.assertEqual(q_replay["mode"], "queue")
        self.assertTrue(q_replay["is_returning_replay"])

        # Once queue is drained, display falls back to ambient rotation
        amb = self.client.get("/api/slideshow/next?cursor=0").json()
        self.assertEqual(amb["mode"], "ambient")

    def test_concurrent_uploads_queue_cleanly(self) -> None:
        img = make_test_image("PNG")

        def upload_one(idx: int) -> int:
            res = self.client.post(
                "/api/upload",
                data={"name": f"Visitor {idx}", "consent": "true"},
                files=[("files", (f"img_{idx}.png", img, "image/png"))],
            )
            return res.status_code

        with ThreadPoolExecutor(max_workers=5) as pool:
            statuses = list(pool.map(upload_one, range(5)))

        self.assertEqual(statuses, [201, 201, 201, 201, 201])
        st = self.client.get("/api/slideshow/status").json()
        self.assertEqual(st["queued_count"], 5)
        self.assertEqual(st["active_photo_count"], 5)

    def test_visitor_can_delete_own_photos(self) -> None:
        img = make_test_image("PNG")
        res = self.client.post(
            "/api/upload",
            data={"name": "Kiran", "consent": "true"},
            files=[("files", ("kiran.png", img, "image/png"))],
        )
        data = res.json()
        vid = data["visitor_id"]
        token = data["visitor_token"]
        fname = data["photos"][0]["filename"]

        # Wrong token fails
        bad_del = self.client.delete(
            f"/api/visitors/{vid}/photos",
            headers={"X-Visitor-Token": "wrong-token"},
        )
        self.assertEqual(bad_del.status_code, 403)

        # Valid token removes photo and deletes file
        ok_del = self.client.delete(
            f"/api/visitors/{vid}/photos",
            headers={"X-Visitor-Token": token},
        )
        self.assertEqual(ok_del.status_code, 200)
        self.assertEqual(ok_del.json()["removed_count"], 1)
        self.assertFalse((self.upload_dir / fname).exists())


if __name__ == "__main__":
    unittest.main()
