"""Install the browser modules, audio assets and license notices for OSMD Playback."""

import argparse
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def install(destination, licenses):
    """Copy the complete browser package and notices, preserving other files.

    Args:
        destination: Directory served by the web server.
        licenses: Directory for third-party notices and the library license.
    """
    shutil.copytree(ROOT / "browser", destination, dirs_exist_ok=True)
    shutil.copytree(ROOT / "licenses", licenses, dirs_exist_ok=True)
    shutil.copyfile(ROOT / "LICENSE", licenses / "osmd-playback-LICENSE.txt")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path, help="target directory for osmd_player.js and its assets")
    parser.add_argument("--licenses", type=Path, required=True, help="target directory for license notices")
    args = parser.parse_args()
    install(args.destination, args.licenses)
