"""PyInstaller entry point. Workers are Qt threads; no separate RAW program."""
from multiprocessing import freeze_support

if __name__ == "__main__":
    freeze_support()
    from photocropmanager.app import main
    raise SystemExit(main())

