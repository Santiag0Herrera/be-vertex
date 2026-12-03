import logging

from fastapi import HTTPException
from sqlalchemy.orm import Session
from starlette import status

from app.jobs import validate_trx
from app.models import CustomersBalance, Trx

logger = logging.getLogger("manual_reconciliation")

MANUALLY_RECONCILABLE_STATUSES = ("pendiente", "vencida")


class ManualReconciliationService:
    """Reconcile one receipt by hand, with the same effects as the Interbanking job."""

    def __init__(self, db: Session, user: dict):
        self.db = db
        self.user = user

    def reconcile(self, trx_id: int) -> dict:
        row = (
            self.db.query(Trx, CustomersBalance)
            .join(CustomersBalance, CustomersBalance.id == Trx.account_id)
            .filter(Trx.id == trx_id, Trx.entity_id == self.user["entity_id"])
            .one_or_none()
        )
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Transaction not found",
            )
        transaction, balance = row
        if transaction.status not in MANUALLY_RECONCILABLE_STATUSES:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Only pending or expired transactions can be reconciled",
            )
        if not balance.enabled:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The customer balance is disabled",
            )

        public_trx_id = transaction.trx_id
        fee_percentage = balance.fee_percentage
        # The job opens its own session; release this one's snapshot first.
        self.db.rollback()

        updated = validate_trx.update_trx_status(
            trx_id=public_trx_id,
            new_status="conciliado",
            customer_balance_id=balance.id,
            trx_amount=transaction.amount,
            fee_percentage=fee_percentage,
            allowed_statuses=MANUALLY_RECONCILABLE_STATUSES,
        )
        if not updated:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Only pending or expired transactions can be reconciled",
            )

        logger.info(
            "[MANUAL RECONCILIATION] trx_id=%s user_id=%s entity_id=%s",
            public_trx_id,
            self.user.get("id"),
            self.user["entity_id"],
        )

        self.db.expire_all()
        reconciled = self.db.query(Trx).filter(Trx.id == trx_id).one()
        return {
            "id": reconciled.id,
            "trx_id": reconciled.trx_id,
            "status": reconciled.status,
            "reconciled_at": reconciled.reconciled_at,
            "applied_fee_percentage": reconciled.applied_fee_percentage,
            "fee_amount": reconciled.fee_amount,
        }
