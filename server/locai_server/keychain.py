"""The Hugging Face token lives in the macOS Keychain."""

import keyring
import keyring.errors

from .errors import AppError

SERVICE, ACCOUNT = "app.locai.desktop", "huggingface"


class Keychain:
    def __init__(self):
        try:
            self._token = keyring.get_password(SERVICE, ACCOUNT)
        except keyring.errors.KeyringError:  # macOS asked and the answer was no: the app works without it
            self._token = None

    def get(self) -> str | None:
        return self._token

    def set(self, token: str) -> None:
        try:
            keyring.set_password(SERVICE, ACCOUNT, token)
        except keyring.errors.KeyringError:
            raise AppError("keychain", "macOS did not let the app save the token in the Keychain") from None
        self._token = token

    def clear(self) -> None:
        try:
            keyring.delete_password(SERVICE, ACCOUNT)
        except keyring.errors.PasswordDeleteError:  # there was none
            pass
        except keyring.errors.KeyringError:
            raise AppError("keychain", "macOS did not let the app remove the token from the Keychain") from None
        self._token = None
