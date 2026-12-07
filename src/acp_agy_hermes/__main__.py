"""Allow `python -m acp_agy_hermes` execution."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
