"""Exercise the real asset installer in a disposable runtime tree without service actions."""
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class TestDeliveryAssets(unittest.TestCase):
    def test_runtime_layout_and_non_destructive_refresh(self):
        with tempfile.TemporaryDirectory() as directory:
            target=Path(directory)/'runtime'
            for _ in range(2):
                subprocess.run(['bash', str(ROOT/'deploy/install-delivery-assets.sh'), str(target)], check=True)
                for entry in ['web-acceptance/ai-usage.cjs','web-acceptance/run-case.cjs','web-acceptance/midscene-web-acceptance.service',
                              'web-acceptance/nps-qa.py','web-acceptance/nps-workbench.cjs',
                              'web-acceptance/nps.cjs','web-acceptance/nps-evidence.cjs','web-acceptance/nps-page.cjs',
                              'web-acceptance/nps-dashboard.cjs','web-acceptance/20-nps.conf',
                              'web-acceptance/sites.example.json','visual-regression/midscene-visual-regression.service',
                              'visual-regression/midscene-visual-regression.timer']:
                    self.assertEqual((target/'deploy'/entry).read_bytes(),(ROOT/'deploy'/entry).read_bytes())
                config=target/'deploy/web-acceptance/sites.json'
                if config.exists():
                    self.assertEqual(config.read_text(),'private')
                else:
                    config.write_text('private')
            self.assertIn('install-delivery-assets.sh',(ROOT/'deploy/install-server.sh').read_text())

    def test_standalone_installer_requires_explicit_destination(self):
        for args in ([], [''], ['/'], ['.']):
            result=subprocess.run(['bash',str(ROOT/'deploy/install-delivery-assets.sh'),*args],capture_output=True)
            self.assertNotEqual(result.returncode,0)
