"""Make text from agents and files safe to look at."""

import unicodedata


def show_invisible(text: str) -> str:
    r"""Write characters that hide or reorder text as codes, such as \u202e."""
    return "".join(
        char
        if char in "\n\t" or unicodedata.category(char) not in ("Cc", "Cf", "Cs")
        else char.encode("ascii", "backslashreplace").decode()
        if ord(char) > 127
        else f"\\x{ord(char):02x}"
        for char in text
    )
