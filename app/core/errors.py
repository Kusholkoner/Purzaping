class AppError(Exception):
    """Domain error rendered as {"status":"error","error":{code,message,details}}."""

    def __init__(self, code: str, message: str, status: int = 400, details: dict | None = None):
        super().__init__(message)
        self.code, self.message, self.status, self.details = code, message, status, details or {}


class DuplicateError(Exception):
    """Unique-constraint violation (used for idempotency / duplicate-message prevention)."""
