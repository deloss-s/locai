"""The Hugging Face token lives in the macOS Keychain."""

import keyring
import keyring.errors

SERVICE, ACCOUNT = "app.locai.desktop", "huggingface"


class Keychain:
    def __init__(self):
        self._token = keyring.get_password(SERVICE, ACCOUNT)

    def get(self) -> str | None:
        return self._token

    def set(self, token: str) -> None:
        keyring.set_password(SERVICE, ACCOUNT, token)
        self._token = token

    def clear(self) -> None:
        try:
            keyring.delete_password(SERVICE, ACCOUNT)
        except keyring.errors.PasswordDeleteError:
            pass
        self._token = None
