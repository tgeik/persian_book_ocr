"""
Lightweight ANSI terminal colour helpers.

Usage:
    from ._term import c, style
    print(c.GREEN + "ok" + c.RESET)
    print(style.bold("hello"))
"""
import os
import sys

# Disable colours when not writing to a real terminal or when the user has
# set NO_COLOR (https://no-color.org/) or TERM=dumb.
_USE_COLOR = (
    sys.stdout.isatty()
    and os.environ.get("NO_COLOR") is None
    and os.environ.get("TERM", "") != "dumb"
)

def _esc(code: str) -> str:
    return f"\033[{code}m" if _USE_COLOR else ""

class _Colors:
    RESET   = _esc("0")
    BOLD    = _esc("1")
    DIM     = _esc("2")

    # Foreground
    RED     = _esc("31")
    GREEN   = _esc("32")
    YELLOW  = _esc("33")
    BLUE    = _esc("34")
    MAGENTA = _esc("35")
    CYAN    = _esc("36")
    WHITE   = _esc("37")

    # Bright foreground
    BRED    = _esc("91")
    BGREEN  = _esc("92")
    BYELLOW = _esc("93")
    BBLUE   = _esc("94")
    BMAGENTA= _esc("95")
    BCYAN   = _esc("96")
    BWHITE  = _esc("97")

c = _Colors()

class _Style:
    def bold(self, text: str) -> str:
        return f"{c.BOLD}{text}{c.RESET}"

    def dim(self, text: str) -> str:
        return f"{c.DIM}{text}{c.RESET}"

    def ok(self, text: str) -> str:
        """Green checkmark prefix."""
        return f"{c.BGREEN}✔{c.RESET} {text}"

    def warn(self, text: str) -> str:
        """Yellow warning prefix."""
        return f"{c.BYELLOW}⚠{c.RESET}  {text}"

    def err(self, text: str) -> str:
        """Red error prefix."""
        return f"{c.BRED}✘{c.RESET} {text}"

    def info(self, text: str) -> str:
        """Cyan info prefix."""
        return f"{c.CYAN}→{c.RESET} {text}"

style = _Style()


def confidence_color(level: str) -> str:
    """Return an ANSI-coloured version of a confidence level string."""
    mapping = {
        "HIGH":   c.BGREEN  + level + c.RESET,
        "MEDIUM": c.BYELLOW + level + c.RESET,
        "LOW":    c.BRED    + level + c.RESET,
    }
    return mapping.get(level.upper(), level)


def print_header(title: str, width: int = 60) -> None:
    line = "─" * width if _USE_COLOR else "-" * width
    print(f"\n{c.BOLD}{c.BBLUE}{line}{c.RESET}")
    print(f"{c.BOLD}{c.BBLUE}  {title}{c.RESET}")
    print(f"{c.BOLD}{c.BBLUE}{line}{c.RESET}")


def print_section(title: str) -> None:
    print(f"\n{c.BOLD}{c.BCYAN}┌─ {title} {c.RESET}")


import re

def _strip_ansi(text: str) -> str:
    """Strip ANSI color codes to compute visual character length."""
    return re.sub(r'\x1b\[[0-9;]*m', '', text)

def print_summary_table(rows: list[tuple[str, str]], title: str = "Summary") -> None:
    """Print a simple two-column table with a title."""
    print_section(title)
    if not rows:
        return
    # Compute column width based on visible character length (ignoring ANSI color codes)
    key_w = max(len(_strip_ansi(r[0])) for r in rows) + 2
    for key, val in rows:
        vis_len = len(_strip_ansi(key))
        padding = " " * (key_w - vis_len)
        print(f"  {c.CYAN}{key}{c.RESET}{padding}{val}")
    print()
