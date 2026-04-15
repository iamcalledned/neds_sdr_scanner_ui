"""
Neds SDR Control App Launcher

This file is for convenience to launch the app from the project root.
The main entry point is `neds_sdr.__main__`.

If this file is executed from inside the `neds_sdr` package directory, it
adjusts the import path so the package can still be imported correctly.
"""
import os
import runpy
import sys

if __name__ == "__main__":
    package_dir = os.path.dirname(__file__)
    parent_dir = os.path.dirname(package_dir)
    if "neds_sdr" in sys.modules:
        del sys.modules["neds_sdr"]
    if parent_dir not in sys.path:
        sys.path.insert(0, parent_dir)

    main_path = os.path.join(package_dir, "__main__.py")
    runpy.run_path(main_path, run_name="__main__")
