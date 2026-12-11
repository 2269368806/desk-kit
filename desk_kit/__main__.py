"""让 python -m desk_kit 直接可用。"""

from desk_kit.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
