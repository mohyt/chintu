"""Keep the tests away from the owner's own files: without this, a computer whose DATA_HOME is set up
would get the tests' notes in its real vault. Import it in every test module that creates an app."""

import os
from pathlib import Path

from chintu_gateway import okf

os.environ.pop("DATA_HOME", None)
okf.DATA_HOME_FILE = Path(os.devnull)
