"""Coloured, prefixed console logging so the demo's interleaved processes are readable."""
import os
import sys
import time

_COL = {"red": 31, "green": 32, "yellow": 33, "blue": 34, "magenta": 35, "cyan": 36, "white": 37, "grey": 90}
_USE = sys.stdout.isatty() or os.environ.get("FORCE_COLOR")


def _c(text, colour, bold=False):
    if not _USE:
        return text
    return f"\033[{'1;' if bold else ''}{_COL[colour]}m{text}\033[0m"


class Log:
    def __init__(self, name: str, colour: str = "white"):
        self.name, self.colour = name, colour

    def _out(self, msg, colour=None, bold=False):
        if os.environ.get("RESQBOX_QUIET"):
            return
        ts = time.strftime("%H:%M:%S")
        print(f"{_c(ts, 'grey')} {_c(f'[{self.name:^11}]', self.colour, True)} {_c(msg, colour, bold) if colour else msg}",
              flush=True)

    def info(self, msg):
        self._out(msg)

    def good(self, msg):
        self._out(msg, "green", True)

    def warn(self, msg):
        self._out(msg, "yellow")

    def bad(self, msg):
        self._out(msg, "red", True)
