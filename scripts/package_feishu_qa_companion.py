"""Build a portable Feishu Skill from exactly the rules loaded by the workbench."""
import argparse
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


def build(target):
    root = Path(__file__).resolve().parents[1]
    folder = root / 'skills' / 'feishu-qa-companion'
    entries = {name: folder / name for name in
               ('SKILL.md', 'scripts/workbench_link.py', 'scripts/progress.cjs')}
    entries['scripts/workbench-companion.js'] = root / 'js' / 'workbench-companion.js'
    with ZipFile(target, 'w') as archive:
        for name, source in entries.items():
            entry = ZipInfo(f'{folder.name}/{name}', (2026, 1, 1, 0, 0, 0))
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, source.read_bytes(), compress_type=ZIP_DEFLATED)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    build(parser.parse_args().output)
