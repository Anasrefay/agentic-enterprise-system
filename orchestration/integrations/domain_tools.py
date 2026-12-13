from datetime import date

from sqlalchemy.orm import Session

from orchestration.contracts.tools import DomainTools

from domain.tools.refund import get_order,check_return_policy,calculate_refund,prepare_refund,commit_refund


class DomainToolsAdapter:
    """Adapter connecting orchestration to M4 domain tools."""

    def get_order(self,session: Session,order_id: str,) -> dict | None:
        return get_order(session, order_id)

    def check_return_policy(self,session: Session,order_id: str,today: date,) -> dict:
        return check_return_policy(session, order_id, today)

    def calculate_refund(self,session: Session,order_id: str,requested_items: list[dict] | None = None,) -> dict:
        return calculate_refund(session, order_id, requested_items)

    def prepare_refund(self,session: Session,order_id: str,requested_items: list[dict] | None = None,) -> dict:
        return prepare_refund(session, order_id, requested_items)

    def commit_refund(self,session: Session,prepared_refund: dict,approved: bool,idempotency_key: str,) -> dict:
        return commit_refund(session,prepared_refund,approved,idempotency_key,)
