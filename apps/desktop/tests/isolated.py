"""A home folder of the tests' own: writing a first config makes the agent's work folder there.
Import it in every test module that may write one."""

import atexit
import os
import tempfile

_home = tempfile.TemporaryDirectory()
atexit.register(_home.cleanup)
os.environ["HOME"] = _home.name
