import logging

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import HTTPException
from sqlalchemy.orm import Session
from starlette import status

from app.models import TransactionDocument, Trx
from app.services.DocumentStorageService import (
    DocumentStorageConfigurationError,
    DocumentStorageService,
)

logger = logging.getLogger("receipt_deletion")

RECONCILED_STATUS = "conciliado"


class ReceiptDeletionService:
    """Hard-delete an unreconciled receipt: its trx row, its document row and its S3 object.

    A reconciled receipt credited the customer balance, so it can never be deleted.
    """

    def __init__(
        self,
        db: Session,
        user: dict,
        storage: DocumentStorageService | None = None,
    ):
        self.db = db
        self.user = user
        self._storage = storage

    @property
    def storage(self) -> DocumentStorageService:
        if self._storage is None:
            self._storage = DocumentStorageService()
        return self._storage

    def delete(self, trx_id: int) -> dict:
        entity_id = self.user["entity_id"]
        try:
            # Row lock serializes against validate_trx.update_trx_status: if the job
            # reconciles first we see 'conciliado'; if we delete first its UPDATE hits 0 rows.
            transaction = (
                self.db.query(Trx)
                .filter(Trx.id == trx_id, Trx.entity_id == entity_id)
                .with_for_update()
                .one_or_none()
            )
            if transaction is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Transaction not found",
                )
            if (
                transaction.status == RECONCILED_STATUS
                or transaction.reconciled_at is not None
            ):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Reconciled receipts cannot be deleted",
                )

            document = (
                self.db.query(TransactionDocument)
                .filter(TransactionDocument.trx_id == transaction.id)
                .with_for_update()
                .one_or_none()
            )
            object_key = (
                document.object_key
                if document is not None and document.status != "deleted"
                else None
            )
            audit = {
                "id": transaction.id,
                "trx_id": transaction.trx_id,
                "status": transaction.status,
                "client_id": transaction.client_id,
                "account_id": transaction.account_id,
                "amount": transaction.amount,
                "date": transaction.date.isoformat() if transaction.date else None,
                "document_name": transaction.document_name,
                "document_id": document.id if document is not None else None,
                "object_key": object_key,
            }

            if document is not None:
                self.db.delete(document)
                self.db.flush()
            deleted = (
                self.db.query(Trx)
                .filter(
                    Trx.id == transaction.id,
                    Trx.entity_id == entity_id,
                    Trx.status != RECONCILED_STATUS,
                    Trx.reconciled_at.is_(None),
                )
                .delete(synchronize_session=False)
            )
            if deleted != 1:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Reconciled receipts cannot be deleted",
                )
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise

        logger.info(
            "[RECEIPT DELETED] user_id=%s entity_id=%s receipt=%s",
            self.user.get("id"),
            entity_id,
            audit,
        )

        # The database is the source of truth; the object is removed after commit so a
        # storage failure never leaves a row pointing at a missing file.
        storage_deleted = object_key is None
        if object_key:
            try:
                self.storage.delete(object_key)
                storage_deleted = True
            except (BotoCoreError, ClientError, DocumentStorageConfigurationError):
                logger.exception(
                    "[RECEIPT DELETED] S3 object could not be removed; delete it manually"
                    " entity_id=%s object_key=%s",
                    entity_id,
                    object_key,
                )

        return {
            "id": audit["id"],
            "trx_id": audit["trx_id"],
            "deleted": True,
            "storage_deleted": storage_deleted,
        }
