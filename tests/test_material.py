import os
import sys
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from chxhx.material import build_user_content, load_materials
from tests.support import cleanup, make_temp


def docx(path, text):
    body = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body><w:p><w:r><w:t>%s</w:t></w:r></w:p></w:body></w:document>"
    ) % text
    with zipfile.ZipFile(str(path), "w") as zf:
        zf.writestr("word/document.xml", body)


class MaterialTests(unittest.TestCase):
    def setUp(self):
        self.tmp = make_temp("chxhx-material-")
        self.materials = self.tmp / "materials"
        self.materials.mkdir()
        self.env = mock.patch.dict(os.environ, {"CHXHX_MATERIALS": str(self.materials)}, clear=False)
        self.env.start()

    def tearDown(self):
        self.env.stop()
        cleanup(self.tmp)

    def test_emoji_text_and_docx(self):
        (self.materials / "需求.md").write_text("做一个记账应用 🚀，分类 😀。\n", encoding="utf-8")
        docx(self.materials / "说明.docx", "DOCX 里的 emoji 🎉 和中文。")
        bundle = load_materials()
        self.assertIn("🚀", bundle.text)
        self.assertIn("😀", bundle.text)
        self.assertIn("🎉", bundle.text)
        self.assertEqual(bundle.document_files, 1)
        self.assertEqual(bundle.text_files, 1)

    def test_image_content(self):
        # 1x1 PNG
        png = bytes.fromhex(
            "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
            "0000000d49444154789c6360000000020001e221bc330000000049454e44ae426082"
        )
        (self.materials / "icon.png").write_bytes(png)
        bundle = load_materials()
        content = build_user_content("hi", bundle)
        self.assertIsInstance(content, list)
        self.assertIn("data:image/png;base64,", content[1]["image_url"]["url"])

    def test_pptx_and_xlsx(self):
        pptx = self.materials / "方案.pptx"
        slide = (
            '<?xml version="1.0"?><p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
            'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><p:cSld><p:spTree><p:sp><p:txBody>'
            "<a:p><a:r><a:t>PPT 方案 🚀</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld></p:sld>"
        )
        with zipfile.ZipFile(str(pptx), "w") as zf:
            zf.writestr("ppt/slides/slide1.xml", slide)
        xlsx = self.materials / "数据.xlsx"
        shared = (
            '<?xml version="1.0"?><sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            "<si><t>表格内容 😀</t></si></sst>"
        )
        with zipfile.ZipFile(str(xlsx), "w") as zf:
            zf.writestr("xl/sharedStrings.xml", shared)
        bundle = load_materials()
        self.assertIn("PPT 方案 🚀", bundle.text)
        self.assertIn("表格内容 😀", bundle.text)
        self.assertGreaterEqual(bundle.document_files, 2)

    def test_traversal_not_relevant(self):
        bundle = load_materials()
        self.assertEqual(bundle.count, 0)


if __name__ == "__main__":
    unittest.main()
