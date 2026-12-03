import os
import subprocess
import sys

import pytest

from jobhunter.ui.app import APP_ID

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="accesos directos de Windows")


def test_set_app_id_on_shortcut(tmp_path):
    from jobhunter.ui.shortcut import get_app_id, set_app_id

    lnk = tmp_path / "test.lnk"
    script = (
        "$l = (New-Object -ComObject WScript.Shell).CreateShortcut($env:LNK); "
        "$l.TargetPath = $env:ComSpec; $l.Save()"
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-Command", script],
        check=True,
        env={**os.environ, "LNK": str(lnk)},
    )
    assert get_app_id(lnk) is None
    set_app_id(lnk)
    assert get_app_id(lnk) == APP_ID
