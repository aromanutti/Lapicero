"""Launch Lapicero with ``python main.py``."""

import os
import sys

from lapicero.app import LapiceroWindow
from lapicero.icons import app_icon
from lapicero.perf import create_application


def main():
    if sys.platform == "win32":
        # Own taskbar identity, so Windows shows Lapicero's icon instead of python's.
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Lapicero.Notes")
    app = create_application(sys.argv)  # Set LAPICERO_PERF_LOG to log slow events.
    app.setWindowIcon(app_icon())
    # The AI bridge lets local AI tools see and write ink; set LAPICERO_AI_BRIDGE=0 to turn it off.
    window = LapiceroWindow(ai_bridge=os.environ.get("LAPICERO_AI_BRIDGE", "1") != "0")
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
