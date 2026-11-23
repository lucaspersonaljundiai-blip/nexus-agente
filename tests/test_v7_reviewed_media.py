from pathlib import Path
import shutil
import tempfile
import unittest
from scripts.v7_reviewed_media import load_audio_release

ROOT = Path(__file__).resolve().parents[1]


class ReviewedMediaTests(unittest.TestCase):
    def test_exact_solo_assets_are_present_and_hash_verified(self):
        assets = load_audio_release(ROOT)
        self.assertEqual(len(assets),10)
        self.assertIn('exam_kind',assets)
        self.assertNotIn('reschedule_done',assets)
        self.assertNotEqual(assets['exams'].sha256,assets['exam_kind'].sha256)

    def test_changed_recording_bytes_are_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root/'docs').mkdir(); (root/'private_assets').mkdir()
            shutil.copyfile(ROOT/'docs/V7_AUDIO_EDITED_RELEASE.json',root/'docs/V7_AUDIO_EDITED_RELEASE.json')
            for source in (ROOT/'private_assets').glob('v7_*.b64'):
                shutil.copyfile(source,root/'private_assets'/source.name)
            path = root/'private_assets/v7_welcome.mp3.b64'
            content = path.read_text()
            path.write_text(('A' if content[0]!='A' else 'B')+content[1:])
            with self.assertRaises(PermissionError):
                load_audio_release(root)


if __name__ == '__main__':
    unittest.main()
