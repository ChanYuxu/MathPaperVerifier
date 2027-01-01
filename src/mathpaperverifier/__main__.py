"""Module entrypoint; identical workflow and contracts to run.py and mpv."""
from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
