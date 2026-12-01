"""Qt entry point and deterministic startup smoke check."""

import argparse
import json
from pathlib import Path
import sys

from PySide6.QtCore import QBuffer, QIODeviceBase, QTimer
from PySide6.QtGui import QImageReader
from PySide6.QtWidgets import QApplication

from . import __version__
from .themes.theme_manager import ThemeManager
from .ui.main_window import MainWindow


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PhotoCropManager")
    parser.add_argument("--smoke-test", action="store_true", help="show, verify and close the window")
    parser.add_argument("--config-dir", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--smoke-report", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--smoke-screenshot", type=Path, help=argparse.SUPPRESS)
    checks = parser.add_mutually_exclusive_group()
    checks.add_argument("--validate-package", type=Path, help=argparse.SUPPRESS)
    checks.add_argument("--validate-package-reopen", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if (args.smoke_report or args.smoke_screenshot) and not args.smoke_test:
        parser.error("Smoke report and screenshot require --smoke-test")
    validation = args.validate_package or args.validate_package_reopen
    if validation:
        if args.smoke_test:
            parser.error("Choose one validation mode")
        expected_config = validation.resolve() / "configuration"
        if not validation.is_dir() or args.config_dir is None or args.config_dir.resolve() != expected_config:
            parser.error("The package diagnostic needs an explicit isolated configuration directory")

    app = QApplication([sys.argv[0]])
    app.setApplicationName("PhotoCropManager")
    app.setApplicationVersion(__version__)
    window = MainWindow(ThemeManager(args.config_dir))
    window.show()

    if validation:
        from .package_validation import validate
        QTimer.singleShot(0, lambda: app.exit(validate(app, window, validation, reopen=bool(args.validate_package_reopen))))
    elif args.smoke_test:
        def verify_and_close() -> None:
            handle = window.windowHandle()
            ok = window.isVisible() and handle is not None and handle.isExposed()
            print(f"Qt startup: {'PASS' if ok else 'FAIL'}; platform={app.platformName()}; "
                  f"theme={window.manager.applied.id}", flush=True)
            try:
                report = dict(exposed=ok, qt=app.platformName(), version=__version__,
                              frozen=bool(getattr(sys, "frozen", False)), config=str(window.manager.root),
                              title=window.windowTitle(), photo_count=len(window.entries), task_count=len(window.queue.tasks),
                              recovery_count=len(list(window.recovery_root.glob("*.cropjob"))),
                              formats=sorted(bytes(fmt).decode("ascii") for fmt in QImageReader.supportedImageFormats()),
                              builtin_themes=[theme.id for theme in window.manager.builtins])
                if args.smoke_screenshot:
                    encoded = QBuffer()
                    encoded.open(QIODeviceBase.OpenModeFlag.WriteOnly)
                    if not window.grab().save(encoded, "PNG"):
                        raise OSError("Windows Qt screenshot encoding failed")
                    with args.smoke_screenshot.open("xb") as stream:
                        stream.write(encoded.data().data())
                if args.smoke_report:
                    with args.smoke_report.open("x", encoding="utf-8") as stream:
                        json.dump(report, stream, ensure_ascii=False, indent=2)
            except (OSError, ValueError):
                ok = False
            app.exit(0 if ok else 1)

        QTimer.singleShot(500, verify_and_close)
    else:
        QTimer.singleShot(350, window.offer_recovery)
    return app.exec()
