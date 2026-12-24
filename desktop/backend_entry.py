"""Entry point of the packaged backend."""

import multiprocessing
import sys

from muse.__main__ import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main())
