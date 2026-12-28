"""Run the local RetryLedger tools with python -m retryledger."""

import sys

from retryledger.cli.commands import main

if __name__ == "__main__":
    main(sys.argv[1:])
