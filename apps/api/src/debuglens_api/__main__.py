"""Allow ``python -m debuglens_api`` as an alternative to ``debuglens-api``."""

from debuglens_api.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
