class AppError(Exception):
    """Shown to the user. `code` lets the window choose what to offer."""

    def __init__(self, code: str, message: str, status: int = 400, **details):
        super().__init__(message)
        self.code, self.message, self.status, self.details = code, message, status, details
