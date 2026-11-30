"""Write the live application's OpenAPI document to standard output."""

import json

from .app import app


def main() -> None:
    print(json.dumps(app.openapi(), ensure_ascii=False, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
