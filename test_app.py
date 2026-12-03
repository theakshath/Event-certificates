import io
import json
import os
import time
import unittest
import zipfile
from pathlib import Path

import pymupdf as fitz

from app import OUTPUT_DIR, UPLOAD_DIR, app


def create_sample_template_pdf(include_placeholder: bool = True) -> bytes:
    """Create an authorized blank certificate PDF in memory for testing."""
    doc = fitz.open()
    page = doc.new_page(width=842, height=595)
    page.draw_rect(fitz.Rect(24, 24, 818, 571), color=(0.15, 0.25, 0.55), width=3)
    page.insert_text((240, 140), "CERTIFICATE OF COMPLETION", fontsize=24, color=(0.1, 0.15, 0.35))
    page.insert_text((310, 210), "This certificate is proudly presented to", fontsize=14, color=(0.3, 0.3, 0.3))
    if include_placeholder:
        page.insert_text((365, 290), "{{NAME}}", fontsize=28, color=(0.08, 0.22, 0.52))
    page.insert_text((260, 360), "For successfully completing the workshop.", fontsize=14, color=(0.3, 0.3, 0.3))
    pdf_bytes = doc.tobytes()
    doc.close()
    return pdf_bytes


class CertificatePersonalizerTests(unittest.TestCase):
    def setUp(self):
        app.config["TESTING"] = True
        self.client = app.test_client()
        self.valid_pdf = create_sample_template_pdf(include_placeholder=True)
        self.no_placeholder_pdf = create_sample_template_pdf(include_placeholder=False)

    def _upload_valid_template(self) -> str:
        res = self.client.post(
            "/upload",
            data={"template": (io.BytesIO(self.valid_pdf), "authorized_template.pdf")},
            content_type="multipart/form-data",
        )
        self.assertEqual(res.status_code, 200, res.get_json())
        return res.get_json()["template_id"]

    def test_01_index_page(self):
        res = self.client.get("/")
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"Certificate Personalizer", res.data)

    def test_02_valid_and_invalid_pdf_upload(self):
        # Valid PDF
        tid = self._upload_valid_template()
        self.assertTrue((UPLOAD_DIR / f"{tid}.pdf").exists())

        # Clean up via /remove-template
        rem = self.client.post("/remove-template", json={"template_id": tid})
        self.assertEqual(rem.status_code, 200)
        self.assertFalse((UPLOAD_DIR / f"{tid}.pdf").exists())

        # Invalid extension
        res_ext = self.client.post(
            "/upload",
            data={"template": (io.BytesIO(b"hello"), "not_a_pdf.txt")},
            content_type="multipart/form-data",
        )
        self.assertEqual(res_ext.status_code, 400)

        # Invalid PDF bytes with .pdf extension
        res_bad = self.client.post(
            "/upload",
            data={"template": (io.BytesIO(b"not real pdf content"), "fake.pdf")},
            content_type="multipart/form-data",
        )
        self.assertEqual(res_bad.status_code, 400)

    def test_03_classification_and_manual_selection_modes(self):
        # Mode A: Selectable text present, {{NAME}} missing -> requires_manual_selection=True
        res = self.client.post(
            "/upload",
            data={"template": (io.BytesIO(self.no_placeholder_pdf), "no_placeholder.pdf")},
            content_type="multipart/form-data",
        )
        self.assertEqual(res.status_code, 200, res.get_json())
        body = res.get_json()
        self.assertEqual(body["classification"]["mode"], "selectable_text")
        self.assertTrue(body["requires_manual_selection"])
        self.assertFalse(body["has_placeholder"])
        self.assertEqual(body["diagnostics"]["status"], "missing")
        self.assertIn("CERTIFICATE OF COMPLETION", body["diagnostics"]["extracted_text"])

        # Attempting to generate without selection_box should be rejected with 400
        gen_no_box = self.client.post(
            "/generate",
            data={"template_id": body["template_id"], "names_text": "Priya Sharma"},
            content_type="multipart/form-data",
        )
        self.assertEqual(gen_no_box.status_code, 400)
        self.client.post("/remove-template", json={"template_id": body["template_id"]})

        # Mode B: Real Image-Based PDF created via Pillow + PyMuPDF
        from PIL import Image, ImageDraw
        pil_img = Image.new("RGB", (1200, 850), (248, 250, 252))
        draw = ImageDraw.Draw(pil_img)
        draw.rectangle([30, 30, 1170, 820], outline=(30, 64, 175), width=6)
        img_buf = io.BytesIO()
        pil_img.save(img_buf, format="PNG")

        img_doc = fitz.open()
        img_page = img_doc.new_page(width=842, height=595)
        img_page.insert_image(img_page.rect, stream=img_buf.getvalue())
        img_pdf = img_doc.tobytes()
        img_doc.close()

        res_img = self.client.post(
            "/upload",
            data={"template": (io.BytesIO(img_pdf), "image_certificate.pdf")},
            content_type="multipart/form-data",
        )
        self.assertEqual(res_img.status_code, 200, res_img.get_json())
        body_img = res_img.get_json()
        self.assertEqual(body_img["classification"]["mode"], "image_based")
        self.assertTrue(body_img["requires_manual_selection"])
        self.assertIsNotNone(body_img["ocr"])

        tid_img = body_img["template_id"]
        box = {"x0": 200, "y0": 250, "x1": 642, "y1": 320, "page_index": 0}

        # Live sample preview on image-based PDF
        live = self.client.post(
            "/render-sample-preview",
            data={
                "template_id": tid_img,
                "sample_name": "Ananya Rao",
                "selection_box": json.dumps(box),
                "text_color": "#0F172A",
                "alignment": "center",
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(live.status_code, 200)
        self.assertEqual(live.mimetype, "image/png")
        self.assertTrue(live.data.startswith(b"\x89PNG"))

        # Generate certificates from image-based PDF using manual selection box
        gen_img = self.client.post(
            "/generate",
            data={
                "template_id": tid_img,
                "names_text": "Priya Sharma\nಪ್ರಿಯಾ ಶರ್ಮಾ\nDr. Very Long Recipient Name For Auto Fit Verification",
                "selection_box": json.dumps(box),
                "text_color": "#1E3A8A",
                "alignment": "center",
                "auto_fit": "true",
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(gen_img.status_code, 200, gen_img.get_json())
        gen_payload = gen_img.get_json()
        self.assertEqual(gen_payload["generated_count"], 3)

        dl = self.client.get(gen_payload["download_url"])
        self.assertEqual(dl.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(dl.data), "r") as zf:
            self.assertEqual(len(zf.namelist()), 3)
            for pdf_name in zf.namelist():
                pdf_data = zf.read(pdf_name)
                check_doc = fitz.open(stream=pdf_data, filetype="pdf")
                # Preserve original page dimensions and composited background image
                self.assertAlmostEqual(check_doc[0].rect.width, 842, delta=1)
                self.assertAlmostEqual(check_doc[0].rect.height, 595, delta=1)
                self.assertGreaterEqual(len(check_doc[0].get_images()), 1)

                # Visually verify at pixel level that the name is drawn onto the background image
                rendered_pix = check_doc[0].get_pixmap(dpi=150, alpha=False)
                rendered_img = Image.open(io.BytesIO(rendered_pix.tobytes("png"))).convert("RGB")
                sx = rendered_img.width / 842.0
                sy = rendered_img.height / 595.0
                crop = rendered_img.crop((int(box["x0"] * sx), int(box["y0"] * sy), int(box["x1"] * sx), int(box["y1"] * sy)))
                # Background is (248, 250, 252); drawn text pixels must be significantly darker
                dark_pixels = sum(1 for r, g, b in crop.getdata() if r < 200 or g < 200 or b < 200)
                self.assertGreater(dark_pixels, 150, f"Expected drawn name pixels in {pdf_name}")
                check_doc.close()

        self.client.post("/remove-template", json={"template_id": tid_img})

        # Mode C: Mixed PDF (selectable text + embedded image)
        mixed_doc = fitz.open()
        mpage = mixed_doc.new_page(width=842, height=595)
        mpage.insert_image(fitz.Rect(40, 40, 200, 140), stream=img_buf.getvalue())
        mpage.insert_text((300, 200), "CERTIFICATE {{NAME}}", fontsize=24)
        mixed_pdf = mixed_doc.tobytes()
        mixed_doc.close()

        res_mix = self.client.post(
            "/upload",
            data={"template": (io.BytesIO(mixed_pdf), "mixed.pdf")},
            content_type="multipart/form-data",
        )
        self.assertEqual(res_mix.status_code, 200)
        mix_body = res_mix.get_json()
        self.assertEqual(mix_body["classification"]["mode"], "mixed")
        self.assertTrue(mix_body["has_placeholder"])
        self.client.post("/remove-template", json={"template_id": mix_body["template_id"]})

    def test_03b_split_span_placeholder_and_template_preview(self):
        # Create a PDF where {{NAME}} is split across 3 separate text spans on the same line
        doc = fitz.open()
        page = doc.new_page(width=842, height=595)
        page.insert_text((300, 200), "AWARD CERTIFICATE", fontsize=22)
        page.insert_text((350, 285), "{{", fontsize=28, color=(0.1, 0.2, 0.5))
        page.insert_text((370, 285), "NAME", fontsize=28, color=(0.1, 0.2, 0.5))
        page.insert_text((452, 285), "}}", fontsize=28, color=(0.1, 0.2, 0.5))
        split_pdf = doc.tobytes()
        doc.close()

        res = self.client.post(
            "/upload",
            data={"template": (io.BytesIO(split_pdf), "split_span.pdf")},
            content_type="multipart/form-data",
        )
        self.assertEqual(res.status_code, 200, res.get_json())
        data = res.get_json()
        tid = data["template_id"]
        self.assertIn("preview_url", data)
        self.assertIn("diagnostics", data)
        self.assertIn("AWARD CERTIFICATE", data["diagnostics"]["extracted_text"])

        # Verify template preview PNG endpoint
        prev = self.client.get(data["preview_url"])
        self.assertEqual(prev.status_code, 200)
        self.assertEqual(prev.mimetype, "image/png")
        self.assertTrue(prev.data.startswith(b"\x89PNG"))

        # Verify generation replaces the split placeholder cleanly
        gen = self.client.post(
            "/generate",
            data={"template_id": tid, "names_text": "Priya Sharma"},
            content_type="multipart/form-data",
        )
        self.assertEqual(gen.status_code, 200, gen.get_json())
        dl = self.client.get(gen.get_json()["download_url"])
        self.assertEqual(dl.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(dl.data), "r") as zf:
            pdf_bytes = zf.read(zf.namelist()[0])
            out_doc = fitz.open(stream=pdf_bytes, filetype="pdf")
            out_text = out_doc[0].get_text()
            out_doc.close()
            self.assertIn("Priya Sharma", out_text)
            self.assertNotIn("{{", out_text)
            self.assertNotIn("}}", out_text)

        self.client.post("/remove-template", json={"template_id": tid})

    def test_04_missing_template_on_generate(self):
        res = self.client.post(
            "/generate",
            data={"names_text": "Priya Sharma\nRahul Kumar"},
            content_type="multipart/form-data",
        )
        self.assertEqual(res.status_code, 400)

    def test_05_empty_name_input(self):
        res = self.client.post("/preview", json={"names_text": "   \n  \n"})
        self.assertEqual(res.status_code, 400)

    def test_06_multiple_pasted_names_and_txt_csv_combined_dedup(self):
        # Multiple pasted names
        res1 = self.client.post(
            "/preview",
            json={"names_text": "Priya Sharma\nRahul Kumar\nPriya Sharma\nAnanya Rao"},
        )
        self.assertEqual(res1.status_code, 200)
        d1 = res1.get_json()
        self.assertEqual(d1["names"], ["Priya Sharma", "Rahul Kumar", "Ananya Rao"])
        self.assertEqual(d1["duplicates_removed"], 1)

        # TXT upload
        txt_bytes = "Akash Kumar\nPriya Sharma\nMeera Nair\n".encode("utf-8")
        res_txt = self.client.post(
            "/preview",
            data={
                "names_text": "Priya Sharma\nRahul Kumar",
                "names_file": (io.BytesIO(txt_bytes), "recipients.txt"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(res_txt.status_code, 200)
        d_txt = res_txt.get_json()
        self.assertEqual(
            d_txt["names"],
            ["Priya Sharma", "Rahul Kumar", "Akash Kumar", "Meera Nair"],
        )
        self.assertEqual(d_txt["duplicates_removed"], 1)

        # CSV upload with 'name' header
        csv_with_header = "id,Name,email\n1,Ananya Rao,a@example.com\n2,Rahul Kumar,r@example.com\n3,Vikram Patel,v@example.com\n".encode("utf-8")
        res_csv = self.client.post(
            "/preview",
            data={
                "names_text": "Priya Sharma\nRahul Kumar",
                "names_file": (io.BytesIO(csv_with_header), "recipients.csv"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(res_csv.status_code, 200)
        d_csv = res_csv.get_json()
        self.assertEqual(
            d_csv["names"],
            ["Priya Sharma", "Rahul Kumar", "Ananya Rao", "Vikram Patel"],
        )
        self.assertEqual(d_csv["duplicates_removed"], 1)

        # CSV upload without 'name' header (reads first column)
        csv_no_header = "Suresh Babu,Engineering\nKavya Menon,Design\n".encode("utf-8")
        res_csv2 = self.client.post(
            "/preview",
            data={
                "names_text": "",
                "names_file": (io.BytesIO(csv_no_header), "list.csv"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(res_csv2.status_code, 200)
        self.assertEqual(res_csv2.get_json()["names"], ["Suresh Babu", "Kavya Menon"])

    def test_07_generation_unicode_long_names_custom_font_zip_download_and_cleanup(self):
        tid = self._upload_valid_template()

        names = [
            "Priya Sharma",
            "Ananya Rao",
            "Dr. Venkataramanaswamy Balasubramanian Subrahmanyam-Choudhary",  # Long name
            "ಪ್ರಿಯಾ ಶರ್ಮಾ",  # Kannada Unicode
            "राहुल कुमार",     # Hindi Unicode
            "Priya Sharma",   # Duplicate should be deduplicated if passed via names_text
        ]

        data = {
            "template_id": tid,
            "names_text": "\n".join(names),
            "filename_prefix": "award",
            "auto_fit": "true",
            "preserve_style": "true",
        }

        # Attach a real Windows TTF font if available to test custom font upload
        sample_font = Path(r"C:\Windows\Fonts\arial.ttf")
        if sample_font.exists():
            data["font"] = (io.BytesIO(sample_font.read_bytes()), "arial.ttf")

        res = self.client.post("/generate", data=data, content_type="multipart/form-data")
        self.assertEqual(res.status_code, 200, res.get_json())
        payload = res.get_json()

        self.assertEqual(payload["status"], "completed")
        self.assertEqual(payload["total"], 5)
        self.assertEqual(payload["generated_count"], 5)
        self.assertEqual(payload["failed_count"], 0)
        self.assertEqual(payload["duplicates_removed"], 1)

        job_id = payload["job_id"]
        zip_path = OUTPUT_DIR / f"{job_id}.zip"
        self.assertTrue(zip_path.exists())

        # Download without token should be rejected (403)
        dl_unauth = self.client.get(f"/download/{job_id}")
        self.assertEqual(dl_unauth.status_code, 403)

        # Download ZIP with valid token
        dl = self.client.get(payload["download_url"])
        self.assertEqual(dl.status_code, 200)
        self.assertEqual(dl.mimetype, "application/zip")

        # Retention policy keeps ZIP available until RETENTION_SECONDS expires
        self.assertTrue(zip_path.exists())

        # Inspect ZIP contents
        with zipfile.ZipFile(io.BytesIO(dl.data), "r") as zf:
            entries = zf.namelist()
            self.assertEqual(len(entries), 5)
            self.assertEqual(len(set(entries)), 5)  # No duplicate filenames

            for entry in entries:
                self.assertTrue(entry.endswith(".pdf"))
                pdf_bytes = zf.read(entry)
                doc = fitz.open(stream=pdf_bytes, filetype="pdf")
                self.assertEqual(len(doc), 1)
                extracted_text = doc[0].get_text()
                self.assertNotIn("{{NAME}}", extracted_text)
                doc.close()

        # Clean up uploaded template
        self.client.post("/remove-template", json={"template_id": tid})

    def test_08_async_generation_and_progress(self):
        tid = self._upload_valid_template()
        res = self.client.post(
            "/generate",
            data={
                "template_id": tid,
                "names_json": json.dumps(["Alice Johnson", "Bob Smith", "Charlie Lee"]),
                "async": "true",
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(res.status_code, 202)
        job_id = res.get_json()["job_id"]

        final_data = None
        for _ in range(40):
            prog = self.client.get(f"/progress/{job_id}")
            self.assertEqual(prog.status_code, 200)
            final_data = prog.get_json()
            if final_data["status"] in ("completed", "failed"):
                break
            time.sleep(0.1)

        self.assertIsNotNone(final_data)
        self.assertEqual(final_data["status"], "completed")
        self.assertEqual(final_data["generated_count"], 3)

        # Download and verify ZIP is retained per retention policy
        dl = self.client.get(final_data["download_url"])
        self.assertEqual(dl.status_code, 200)
        self.assertTrue((OUTPUT_DIR / f"{job_id}.zip").exists())
        self.client.post("/remove-template", json={"template_id": tid})

    def test_09_live_font_gallery_and_font_id_pdf_generation(self):
        # 1. Fetch curated font catalog
        res = self.client.get("/api/fonts")
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        expected_cats = {
            "Elegant Script",
            "Handwriting",
            "Calligraphy",
            "Classic Serif",
            "Modern Sans Serif",
            "Bold",
            "Minimal",
        }
        self.assertTrue(expected_cats.issubset(set(data["categories"])))
        self.assertGreaterEqual(len(data["fonts"]), 14)

        # Verify every category has at least 2 real fonts and all font files load with HTTP 200
        for cat in expected_cats:
            cat_fonts = [f for f in data["fonts"] if f["category"] == cat]
            self.assertGreaterEqual(len(cat_fonts), 2, f"Category {cat} missing fonts")

        for f_entry in data["fonts"]:
            f_res = self.client.get(f_entry["file_url"])
            self.assertEqual(f_res.status_code, 200, f"Font file 404 for {f_entry['id']}")
            self.assertGreater(len(f_res.data), 1000)

        first_font = data["fonts"][0]

        # 3. Upload custom TTF and WOFF fonts and verify they appear in /api/fonts
        bundled_ttf = Path(__file__).resolve().parent / "fonts" / "Lato-Regular.ttf"
        if bundled_ttf.exists():
            up = self.client.post(
                "/upload-font",
                data={"font": (io.BytesIO(bundled_ttf.read_bytes()), "custom_test.ttf")},
                content_type="multipart/form-data",
            )
            self.assertEqual(up.status_code, 200, up.get_json())
            self.assertEqual(up.get_json()["category"], "Custom Uploaded")

            # Also test WOFF upload conversion
            from fontTools.ttLib import TTFont
            tt = TTFont(io.BytesIO(bundled_ttf.read_bytes()))
            tt.flavor = "woff"
            woff_buf = io.BytesIO()
            tt.save(woff_buf)
            tt.close()
            up_woff = self.client.post(
                "/upload-font",
                data={"font": (io.BytesIO(woff_buf.getvalue()), "custom_test.woff")},
                content_type="multipart/form-data",
            )
            self.assertEqual(up_woff.status_code, 200, up_woff.get_json())
            cat_res = self.client.get("/api/fonts").get_json()
            self.assertIn("Custom Uploaded", cat_res["categories"])

        # 4. Generate PDF using selected gallery font_id + bold + italic + letter_spacing
        tid = self._upload_valid_template()
        gen = self.client.post(
            "/generate",
            data={
                "template_id": tid,
                "names_text": "Akshath CH\nಪ್ರಿಯಾ ಶರ್ಮಾ",
                "font_id": first_font["id"],
                "bold": "true",
                "italic": "true",
                "letter_spacing": "2.5",
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(gen.status_code, 200, gen.get_json())
        self.assertEqual(gen.get_json()["generated_count"], 2)
        dl = self.client.get(gen.get_json()["download_url"])
        self.assertEqual(dl.status_code, 200)
        self.client.post("/remove-template", json={"template_id": tid})

    def test_10_universal_template_uploads(self):
        from PIL import Image, ImageDraw

        # 1. System status endpoint
        sys_res = self.client.get("/api/system-status")
        self.assertEqual(sys_res.status_code, 200)
        sys_data = sys_res.get_json()
        self.assertIn("libreoffice_available", sys_data)
        self.assertIn("tesseract_available", sys_data)

        # 2. Image templates: PNG, JPG, JPEG, WEBP
        for fmt, ext in [("PNG", ".png"), ("JPEG", ".jpg"), ("JPEG", ".jpeg"), ("WEBP", ".webp")]:
            img = Image.new("RGB", (1000, 700), (245, 247, 250))
            draw = ImageDraw.Draw(img)
            draw.rectangle([20, 20, 980, 680], outline=(30, 64, 175), width=5)
            buf = io.BytesIO()
            img.save(buf, format=fmt)

            res = self.client.post(
                "/upload",
                data={"template": (io.BytesIO(buf.getvalue()), f"blank_cert{ext}")},
                content_type="multipart/form-data",
            )
            self.assertEqual(res.status_code, 200, f"{ext} failed: {res.get_json()}")
            data = res.get_json()
            self.assertEqual(data["source_format"], ext.lstrip("."))
            self.assertTrue(data["requires_manual_selection"])
            self.assertIn("pdf_url", data)
            # Verify /template-file/<id> serves PDF for PDF.js
            pdf_res = self.client.get(data["pdf_url"])
            self.assertEqual(pdf_res.status_code, 200)
            self.assertEqual(pdf_res.mimetype, "application/pdf")
            self.client.post("/remove-template", json={"template_id": data["template_id"]})

        # 3. Multi-page PDF & page selector support
        mp_doc = fitz.open()
        p1 = mp_doc.new_page(width=842, height=595)
        p1.insert_text((100, 100), "Page 1 Blank", fontsize=18)
        p2 = mp_doc.new_page(width=842, height=595)
        p2.insert_text((100, 100), "Page 2 Blank", fontsize=18)
        mp_bytes = mp_doc.tobytes()
        mp_doc.close()

        mp_res = self.client.post(
            "/upload",
            data={"template": (io.BytesIO(mp_bytes), "multipage.pdf")},
            content_type="multipart/form-data",
        )
        self.assertEqual(mp_res.status_code, 200)
        mp_data = mp_res.get_json()
        self.assertEqual(mp_data["page_count"], 2)
        self.assertEqual(len(mp_data["pages"]), 2)
        prev_p2 = self.client.get(f"{mp_data['preview_url']}?page=1")
        self.assertEqual(prev_p2.status_code, 200)
        self.assertTrue(prev_p2.data.startswith(b"\x89PNG"))
        self.client.post("/remove-template", json={"template_id": mp_data["template_id"]})

        # 4. DOCX & PPTX templates (valid OOXML -> converts if LibreOffice present, else clear 422)
        docx_buf = io.BytesIO()
        with zipfile.ZipFile(docx_buf, "w") as zf:
            zf.writestr("word/document.xml", "<w:document xmlns:w='http://schemas.openxmlformats.org/wordprocessingml/2006/main'><w:body><w:p><w:r><w:t>{{NAME}}</w:t></w:r></w:p></w:body></w:document>")
        res_docx = self.client.post(
            "/upload",
            data={"template": (io.BytesIO(docx_buf.getvalue()), "cert.docx")},
            content_type="multipart/form-data",
        )
        if sys_data["libreoffice_available"]:
            self.assertEqual(res_docx.status_code, 200)
        else:
            self.assertEqual(res_docx.status_code, 422)
            self.assertEqual(res_docx.get_json()["missing_dependency"], "libreoffice")

        # 5. Corrupted DOCX & corrupted PNG
        res_bad_docx = self.client.post(
            "/upload",
            data={"template": (io.BytesIO(b"corrupted-not-zip"), "broken.docx")},
            content_type="multipart/form-data",
        )
        self.assertEqual(res_bad_docx.status_code, 400)
        self.assertIn("broken.docx", res_bad_docx.get_json()["error"])

        res_bad_img = self.client.post(
            "/upload",
            data={"template": (io.BytesIO(b"not-a-png"), "broken.png")},
            content_type="multipart/form-data",
        )
        self.assertEqual(res_bad_img.status_code, 400)
        self.assertIn("broken.png", res_bad_img.get_json()["error"])

    def test_11_universal_recipient_extractions(self):
        import openpyxl
        from PIL import Image

        # 1. TXT
        res_txt = self.client.post(
            "/extract-recipients",
            data={"names_file": (io.BytesIO(b"Priya Sharma\n\nRahul Kumar\n"), "names.txt")},
            content_type="multipart/form-data",
        )
        self.assertEqual(res_txt.status_code, 200)
        self.assertEqual(res_txt.get_json()["names"], ["Priya Sharma", "Rahul Kumar"])

        # 2. CSV with column switching
        csv_data = b"id,name,department\n1,Ananya Rao,CS\n2,Akash Kumar,EC\n"
        res_csv = self.client.post(
            "/extract-recipients",
            data={"names_file": (io.BytesIO(csv_data), "list.csv")},
            content_type="multipart/form-data",
        )
        self.assertEqual(res_csv.status_code, 200)
        d_csv = res_csv.get_json()
        self.assertEqual(d_csv["names"], ["Ananya Rao", "Akash Kumar"])
        # Re-extract column 2 (department) via upload_id
        res_csv_col2 = self.client.post(
            "/extract-recipients",
            data={"upload_id": d_csv["upload_id"], "column": "2"},
            content_type="multipart/form-data",
        )
        self.assertEqual(res_csv_col2.status_code, 200)
        self.assertEqual(res_csv_col2.get_json()["names"], ["CS", "EC"])

        # 3. XLSX (openpyxl) multi-sheet & column selection
        wb = openpyxl.Workbook()
        ws1 = wb.active
        ws1.title = "Batch1"
        ws1.append(["ID", "Name"])
        ws1.append([1, "Meera Nair"])
        ws1.append([2, "Vikram Patel"])
        ws2 = wb.create_sheet("Batch2")
        ws2.append(["Recipient"])
        ws2.append(["Suresh Babu"])
        xlsx_buf = io.BytesIO()
        wb.save(xlsx_buf)

        res_xlsx = self.client.post(
            "/extract-recipients",
            data={"names_file": (io.BytesIO(xlsx_buf.getvalue()), "students.xlsx")},
            content_type="multipart/form-data",
        )
        self.assertEqual(res_xlsx.status_code, 200)
        d_xlsx = res_xlsx.get_json()
        self.assertEqual(d_xlsx["sheets"], ["Batch1", "Batch2"])
        self.assertEqual(d_xlsx["names"], ["Meera Nair", "Vikram Patel"])
        res_xlsx_s2 = self.client.post(
            "/extract-recipients",
            data={"upload_id": d_xlsx["upload_id"], "sheet": "Batch2"},
            content_type="multipart/form-data",
        )
        self.assertEqual(res_xlsx_s2.status_code, 200)
        self.assertEqual(res_xlsx_s2.get_json()["names"], ["Suresh Babu"])

        # 4. XLS corrupted error handling
        res_bad_xls = self.client.post(
            "/extract-recipients",
            data={"names_file": (io.BytesIO(b"bad-xls"), "legacy.xls")},
            content_type="multipart/form-data",
        )
        self.assertEqual(res_bad_xls.status_code, 400)
        self.assertIn("legacy.xls", res_bad_xls.get_json()["error"])

        # 5. DOCX (real Word document with paragraphs + table)
        docx_buf = io.BytesIO()
        try:
            import docx as python_docx
            d = python_docx.Document()
            d.add_paragraph("Kavya Menon")
            tbl = d.add_table(rows=1, cols=1)
            tbl.cell(0, 0).text = "Rohan Verma"
            d.save(docx_buf)
        except ImportError:
            with zipfile.ZipFile(docx_buf, "w") as zf:
                zf.writestr(
                    "word/document.xml",
                    "<w:document xmlns:w='http://schemas.openxmlformats.org/wordprocessingml/2006/main'>"
                    "<w:body>"
                    "<w:p><w:r><w:t>Kavya Menon</w:t></w:r></w:p>"
                    "<w:tbl><w:tr><w:tc><w:p><w:r><w:t>Rohan Verma</w:t></w:r></w:p></w:tc></w:tr></w:tbl>"
                    "</w:body></w:document>",
                )
        res_docx = self.client.post(
            "/extract-recipients",
            data={"names_file": (io.BytesIO(docx_buf.getvalue()), "names.docx")},
            content_type="multipart/form-data",
        )
        self.assertEqual(res_docx.status_code, 200)
        d_docx = res_docx.get_json()
        self.assertEqual(d_docx["names"], ["Kavya Menon", "Rohan Verma"])
        self.assertIn("Paragraphs Only", d_docx["sources"])
        self.assertIn("Table 1", d_docx["sources"])

        # 6. JSON (array of objects with field selection)
        json_bytes = json.dumps([
            {"id": 1, "full_name": "Aarav Mehta", "city": "Pune"},
            {"id": 2, "full_name": "Diya Joshi", "city": "Delhi"},
        ]).encode("utf-8")
        res_json = self.client.post(
            "/extract-recipients",
            data={"names_file": (io.BytesIO(json_bytes), "users.json")},
            content_type="multipart/form-data",
        )
        self.assertEqual(res_json.status_code, 200)
        d_json = res_json.get_json()
        self.assertEqual(d_json["names"], ["Aarav Mehta", "Diya Joshi"])
        res_json_city = self.client.post(
            "/extract-recipients",
            data={"upload_id": d_json["upload_id"], "json_field": "city"},
            content_type="multipart/form-data",
        )
        self.assertEqual(res_json_city.status_code, 200)
        self.assertEqual(res_json_city.get_json()["names"], ["Pune", "Delhi"])

        # 7. PDF (selectable text)
        pdf_doc = fitz.open()
        p = pdf_doc.new_page()
        p.insert_text((72, 100), "Neha Kapoor\nSiddharth Roy", fontsize=14)
        pdf_bytes = pdf_doc.tobytes()
        pdf_doc.close()
        res_pdf = self.client.post(
            "/extract-recipients",
            data={"names_file": (io.BytesIO(pdf_bytes), "list.pdf")},
            content_type="multipart/form-data",
        )
        self.assertEqual(res_pdf.status_code, 200)
        self.assertEqual(res_pdf.get_json()["names"], ["Neha Kapoor", "Siddharth Roy"])

        # 8. PNG OCR (succeeds if Tesseract installed, else clear 422 missing_dependency)
        sys_data = self.client.get("/api/system-status").get_json()
        img = Image.new("RGB", (300, 100), (255, 255, 255))
        ibuf = io.BytesIO()
        img.save(ibuf, format="PNG")
        res_img = self.client.post(
            "/extract-recipients",
            data={"names_file": (io.BytesIO(ibuf.getvalue()), "scan.png")},
            content_type="multipart/form-data",
        )
        if not sys_data["tesseract_available"]:
            self.assertEqual(res_img.status_code, 422)
            self.assertEqual(res_img.get_json()["missing_dependency"], "tesseract")

    def test_12_recipient_scenarios_1_to_8(self):
        import openpyxl

        # TEST 1: Enter four names manually -> 4 valid recipients
        t1 = self.client.post("/preview", data={"names_text": "  Akshath CH \nKarn\n\nVijay\nRamya  "})
        self.assertEqual(t1.status_code, 200)
        self.assertEqual(t1.get_json()["names"], ["Akshath CH", "Karn", "Vijay", "Ramya"])

        # TEST 2: Upload TXT with 4 names -> 4 valid recipients
        t2 = self.client.post(
            "/extract-recipients",
            data={"names_file": (io.BytesIO(b"Akshath CH\nKarn\nVijay\nRamya\n"), "t2.txt")},
            content_type="multipart/form-data",
        )
        self.assertEqual(t2.status_code, 200)
        self.assertEqual(t2.get_json()["count"], 4)

        # TEST 3: Upload CSV with 4 names -> 4 valid recipients
        t3 = self.client.post(
            "/extract-recipients",
            data={"names_file": (io.BytesIO(b"name\nAkshath CH\nKarn\nVijay\nRamya\n"), "t3.csv")},
            content_type="multipart/form-data",
        )
        self.assertEqual(t3.status_code, 200)
        self.assertEqual(t3.get_json()["count"], 4)

        # TEST 4: Upload Excel (XLSX) with 4 names -> 4 valid recipients
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(["Name"])
        for n in ("Akshath CH", "Karn", "Vijay", "Ramya"):
            ws.append([n])
        xbuf = io.BytesIO()
        wb.save(xbuf)
        t4 = self.client.post(
            "/extract-recipients",
            data={"names_file": (io.BytesIO(xbuf.getvalue()), "t4.xlsx")},
            content_type="multipart/form-data",
        )
        self.assertEqual(t4.status_code, 200)
        self.assertEqual(t4.get_json()["count"], 4)

        # TEST 5: Two manual + three imported -> 5 recipients (deduped)
        t5 = self.client.post(
            "/preview",
            data={"names_text": "Manual One\nManual Two\nAkshath CH\nKarn\nVijay"},
        )
        self.assertEqual(t5.status_code, 200)
        self.assertEqual(t5.get_json()["total_unique"], 5)

        # TEST 6: Empty recipient list -> validation error
        t6 = self.client.post("/preview", data={"names_text": "   \n  "})
        self.assertEqual(t6.status_code, 400)

        # TEST 7 & 8: Generate separate PDFs after import, edit a name, generate again and verify
        tid = self._upload_valid_template()
        gen1 = self.client.post(
            "/generate",
            data={"template_id": tid, "names_json": json.dumps(t4.get_json()["names"])},
            content_type="multipart/form-data",
        )
        self.assertEqual(gen1.status_code, 200)
        self.assertEqual(gen1.get_json()["generated_count"], 4)
        dl1 = self.client.get(gen1.get_json()["download_url"])
        with zipfile.ZipFile(io.BytesIO(dl1.data), "r") as zf:
            self.assertEqual(len(zf.namelist()), 4)

        # Edit an imported name and generate again
        edited = list(t4.get_json()["names"])
        edited[0] = "Akshath Edited"
        gen2 = self.client.post(
            "/generate",
            data={"template_id": tid, "names_json": json.dumps(edited)},
            content_type="multipart/form-data",
        )
        self.assertEqual(gen2.status_code, 200)
        dl2 = self.client.get(gen2.get_json()["download_url"])
        with zipfile.ZipFile(io.BytesIO(dl2.data), "r") as zf:
            found_edited = False
            for fname in zf.namelist():
                d = fitz.open(stream=zf.read(fname), filetype="pdf")
                if "Akshath Edited" in d[0].get_text():
                    found_edited = True
                d.close()
            self.assertTrue(found_edited)
        self.client.post("/remove-template", json={"template_id": tid})

    def test_13_production_health_retention_and_restart_persistence(self):
        import app as app_mod

        # 1. Health check endpoint
        h = self.client.get("/health")
        self.assertEqual(h.status_code, 200)
        hd = h.get_json()
        self.assertEqual(hd["status"], "healthy")
        self.assertTrue(hd["storage_writable"])

        # 2. Verify all configured storage directories exist
        for d in (
            app_mod.TEMPLATES_DIR,
            app_mod.FONTS_DIR,
            app_mod.RECIPIENTS_DIR,
            app_mod.GENERATED_PDFS_DIR,
            app_mod.ZIPS_DIR,
            app_mod.TMP_DIR,
            app_mod.META_DIR,
        ):
            self.assertTrue(d.exists(), f"Missing storage dir: {d}")

        # 3. Simulate worker/app restart by clearing in-memory dicts after upload & generation
        tid = self._upload_valid_template()
        gen = self.client.post(
            "/generate",
            data={"template_id": tid, "names_text": "Restart Persistence Test"},
            content_type="multipart/form-data",
        )
        self.assertEqual(gen.status_code, 200)
        dl_url = gen.get_json()["download_url"]
        job_id = gen.get_json()["job_id"]

        # Clear in-memory caches (simulates Gunicorn worker restart)
        app_mod.TEMPLATES.clear()
        app_mod.JOBS.clear()

        # Metadata & files on disk must still serve preview, progress, and authorized download
        prev = self.client.get(f"/template-preview/{tid}")
        self.assertEqual(prev.status_code, 200)
        prog = self.client.get(f"/progress/{job_id}")
        self.assertEqual(prog.status_code, 200)
        dl = self.client.get(dl_url)
        self.assertEqual(dl.status_code, 200)
        self.assertEqual(dl.mimetype, "application/zip")

        self.client.post("/remove-template", json={"template_id": tid})

    def test_14_vercel_entrypoint_individual_pdfs_and_storage(self):
        # 1. Verify Vercel entrypoint imports cleanly
        from api.index import app as vercel_app
        self.assertIsNotNone(vercel_app)
        v_client = vercel_app.test_client()
        self.assertEqual(v_client.get("/health").status_code, 200)

        # 2. Verify individual PDF downloads + token auth
        tid = self._upload_valid_template()
        gen = self.client.post(
            "/generate",
            data={"template_id": tid, "names_text": "Priya Sharma\nRahul Kumar"},
            content_type="multipart/form-data",
        )
        self.assertEqual(gen.status_code, 200)
        payload = gen.get_json()
        indiv = payload.get("individual_pdfs", [])
        self.assertEqual(len(indiv), 2)

        # Unauthorized individual PDF request -> 403
        unauth_url = indiv[0]["url"].split("?")[0]
        self.assertEqual(self.client.get(unauth_url).status_code, 403)

        # Authorized individual PDF request -> 200 application/pdf
        pdf_res = self.client.get(indiv[0]["url"])
        self.assertEqual(pdf_res.status_code, 200)
        self.assertEqual(pdf_res.mimetype, "application/pdf")
        d = fitz.open(stream=pdf_res.data, filetype="pdf")
        self.assertIn("Priya Sharma", d[0].get_text())
        d.close()

        self.client.post("/remove-template", json={"template_id": tid})

    def test_15_chunked_batch_and_cancel(self):
        tid = self._upload_valid_template()
        names = [f"Recipient {i:03d}" for i in range(1, 121)]

        # 1. Start chunked generation -> processes first 100 (BATCH_CHUNK_SIZE)
        res = self.client.post(
            "/generate",
            data={
                "template_id": tid,
                "names_json": json.dumps(names),
                "chunked": "true",
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(res.status_code, 202, res.get_json())
        p1 = res.get_json()
        self.assertTrue(p1["chunked"])
        self.assertEqual(p1["status"], "processing")
        self.assertEqual(p1["processed"], 100)
        self.assertEqual(p1["remaining"], 20)
        job_id = p1["job_id"]

        # 2. Process remaining 20 via /generate-batch/<job_id>
        res2 = self.client.post(f"/generate-batch/{job_id}")
        self.assertEqual(res2.status_code, 200, res2.get_json())
        p2 = res2.get_json()
        self.assertEqual(p2["status"], "completed")
        self.assertEqual(p2["processed"], 120)
        self.assertEqual(p2["remaining"], 0)
        self.assertEqual(p2["generated_count"], 120)
        self.assertIsNotNone(p2["download_url"])

        # Verify paginated /job/<job_id>/files endpoint
        page1 = self.client.get(f"/job/{job_id}/files?page=1&per_page=50").get_json()
        self.assertEqual(page1["total"], 120)
        self.assertEqual(page1["total_pages"], 3)
        self.assertEqual(len(page1["items"]), 50)
        page3 = self.client.get(f"/job/{job_id}/files?page=3&per_page=50").get_json()
        self.assertEqual(len(page3["items"]), 20)

        # Verify ZIP contains all 120 readable PDFs
        dl = self.client.get(p2["download_url"])
        self.assertEqual(dl.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(dl.data), "r") as zf:
            entries = zf.namelist()
            self.assertEqual(len(entries), 120)
            sample_pdf = fitz.open(stream=zf.read(entries[0]), filetype="pdf")
            self.assertIn("Recipient 001", sample_pdf[0].get_text())
            sample_pdf.close()

        # 3. Test cancellation mid-batch
        res_c1 = self.client.post(
            "/generate",
            data={
                "template_id": tid,
                "names_json": json.dumps(names),
                "chunked": "true",
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(res_c1.status_code, 202)
        c_job_id = res_c1.get_json()["job_id"]

        cancel_res = self.client.post(f"/cancel/{c_job_id}")
        self.assertEqual(cancel_res.status_code, 200)
        self.assertEqual(cancel_res.get_json()["status"], "cancelled")

        # Subsequent batch step respects cancellation
        after_cancel = self.client.post(f"/generate-batch/{c_job_id}")
        self.assertEqual(after_cancel.status_code, 200)
        self.assertEqual(after_cancel.get_json()["status"], "cancelled")

        self.client.post("/remove-template", json={"template_id": tid})

    def test_16_large_scale_limits_and_streaming_import(self):
        # 1. Verify /limits endpoint exposes configurable limits
        lim_res = self.client.get("/limits")
        self.assertEqual(lim_res.status_code, 200)
        lim = lim_res.get_json()
        self.assertGreaterEqual(lim["max_recipients_per_job"], 10000)
        self.assertGreater(lim["max_list_bytes"], 0)
        self.assertGreater(lim["max_batch_duration_sec"], 0)
        self.assertGreater(lim["max_storage_bytes"], 0)

        # 2. Stream-import 1,200 recipients from TXT with blank rows & duplicates; verify order preserved
        lines = ["", "Alice 001", "Bob 002", "Alice 001"] + [f"User {i:04d}" for i in range(3, 1201)] + [""]
        txt_bytes = "\n".join(lines).encode("utf-8")
        ext_res = self.client.post(
            "/extract-recipients",
            data={"names_file": (io.BytesIO(txt_bytes), "large_list.txt")},
            content_type="multipart/form-data",
        )
        self.assertEqual(ext_res.status_code, 200, ext_res.get_json())
        ext_data = ext_res.get_json()
        self.assertEqual(ext_data["count"], 1201)  # raw non-empty lines
        self.assertEqual(ext_data["unique_count"], 1200)
        self.assertEqual(ext_data["duplicate_count"], 1)
        self.assertEqual(ext_data["empty_rows"], 1)
        self.assertEqual(ext_data["names"][0], "Alice 001")
        self.assertEqual(ext_data["names"][-1], "User 1200")


if __name__ == "__main__":
    unittest.main(verbosity=2)
