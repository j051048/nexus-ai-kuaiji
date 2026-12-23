"""T115: check_secrets 必须覆盖未跟踪新文件，且跳过忽略目录以保证本地与 CI 秒级完成。"""

from __future__ import annotations

import subprocess
import time
from pathlib import Path

from scripts import check_secrets


def test_check_secrets_catches_untracked_file_and_skips_ignored_tmp(tmp_path: Path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / ".gitignore").write_text(".tmp/\n*.local\n", encoding="utf-8")
    (tmp_path / ".tmp").mkdir()
    # 模拟被忽略目录中的大量文件与假密钥，不能拖慢也不能误报
    for idx in range(50):
        (tmp_path / ".tmp" / f"scratch_{idx}.log").write_text(
            "api_key = 'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA'\n",
            encoding="utf-8",
        )
    # 未跟踪的新源码文件含真实样式密钥，必须被抓出！
    (tmp_path / "new_untracked.py").write_text(
        'SECRET_KEY = "ZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZ"\n',
        encoding="utf-8",
    )
    started = time.monotonic()
    hits = check_secrets.scan(tmp_path)
    elapsed = time.monotonic() - started
    assert any(path == "new_untracked.py" for path, _, _ in hits), hits
    assert all(not path.startswith(".tmp/") for path, _, _ in hits), hits
    assert ".tmp" in check_secrets.SKIP_DIRS
    assert elapsed < 3.0

    # FIX08.2: 即使位于 .tmp 下，只要被 git add 强制纳入跟踪，仍必须被检出，不得漏扫
    tracked_tmp = tmp_path / ".tmp" / "tracked_leak.py"
    tracked_tmp.write_text(
        'ACCESS_TOKEN = "YYYYYYYYYYYYYYYYYYYYYYYYYYYYYYYYYYYYYYYY"\n',
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "-f", ".tmp/tracked_leak.py"], cwd=tmp_path, check=True)
    hits_after = check_secrets.scan(tmp_path)
    assert any(path == ".tmp/tracked_leak.py" for path, _, _ in hits_after), hits_after
