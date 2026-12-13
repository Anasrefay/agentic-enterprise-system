from datetime import date
from typing import Protocol

from sqlalchemy.orm import Session


class DomainTools(Protocol):
    """Interface for M4 domain tools."""

    def get_order(self,session: Session,order_id: str,) -> dict | None:
        ...

    def check_return_policy(self,session: Session,order_id: str,today: date,) -> dict:
        ...

    def calculate_refund(self,session: Session,order_id: str,requested_items: list[dict] | None = None,) -> dict:
        ...

    def prepare_refund(self,session: Session,order_id: str,requested_items: list[dict] | None = None,) -> dict:
        ...

    def commit_refund(self,session: Session,prepared_refund: dict,approved: bool,idempotency_key: str,) -> dict:
        ...
