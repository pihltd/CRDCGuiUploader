"""How an upload ended."""
from dataclasses import dataclass


@dataclass
class Result:
    status: str
    message: str
    report: str | None = None
