import re
import unittest
from pathlib import Path

HOME = Path(__file__).resolve().parent


class LegacyLayoutCleanup(unittest.TestCase):
    def test_old_files_removed(self):
        for name in ('layout.py', 'screen_layout.py', 'demo.py', 'demo.cmd'):
            self.assertFalse((HOME / name).exists(), name)

    def test_no_production_imports_or_references(self):
        bad = re.compile(r'(import\s+layout\b|from\s+layout\b|import\s+screen_layout\b|'
                         r'from\s+screen_layout\b|\bscreen_layout\.|\blayout\.TYPES\b|'
                         r'\bsamples/|试跑视频|demo\.cmd|demo\.py)')
        offenders = []
        for path in HOME.glob('*.py'):
            if path.name == Path(__file__).name:
                continue
            text = path.read_text(encoding='utf-8')
            m = bad.search(text)
            if m:
                offenders.append((path.name, m.group(0)))
        self.assertEqual(offenders, [])

    def test_removed_template_functions_and_docs(self):
        masters = (HOME / 'masters.py').read_text(encoding='utf-8')
        for name in ('def kind_of', 'def proposal', 'def apply(', 'TYPES'):
            self.assertNotIn(name, masters)
        split = (HOME / 'split.py').read_text(encoding='utf-8')
        self.assertNotIn('def identify', split)
        self.assertNotIn("template='list'", split)
        replica = (HOME / 'replica.py').read_text(encoding='utf-8')
        self.assertNotIn("return 'table'", replica)
        self.assertNotIn("return 'steps'", replica)
        self.assertNotIn("return 'quote'", replica)
        self.assertNotIn("return 'list'", replica)
        self.assertNotIn("s.pop('text')", replica)
        doc = (HOME / '先读我.txt').read_text(encoding='utf-8')
        for old in ('story', '五类', 'demo.cmd', 'samples', '试跑视频', '02_模板母版', '02_母版库/母版库'):
            self.assertNotIn(old, doc)

    def test_draft_library_required_and_optional_slimmed(self):
        req = (HOME / 'requirements.txt').read_text(encoding='utf-8')
        self.assertIn('pyJianYingDraft', req)
        optional = (HOME / 'optional.txt').read_text(encoding='utf-8')
        self.assertNotIn('pyJianYingDraft', optional)


if __name__ == '__main__':
    unittest.main()
