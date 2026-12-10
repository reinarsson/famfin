"""Print a short-lived GitHub App installation token to stdout. Never log it."""

from __future__ import annotations

import os
import time

import jwt
import requests


def main() -> None:
    """Mint an installation token from GH_APP_* environment variables."""
    with open(os.environ["GH_APP_PRIVATE_KEY_PATH"], encoding="utf-8") as key_file:
        key = key_file.read()
    now = int(time.time())
    app_jwt = jwt.encode(
        {"iat": now - 60, "exp": now + 540, "iss": os.environ["GH_APP_ID"]}, key, algorithm="RS256"
    )
    installation = os.environ["GH_APP_INSTALLATION_ID"]
    response = requests.post(
        f"https://api.github.com/app/installations/{installation}/access_tokens",
        headers={"Authorization": f"Bearer {app_jwt}", "Accept": "application/vnd.github+json"},
        timeout=30,
    )
    response.raise_for_status()
    print(response.json()["token"], end="")


if __name__ == "__main__":
    main()
