import datetime

import pytest
from botocore.exceptions import ClientError
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.jobs import validate_trx
from app.models import (
    Base,
    Clients,
    Currency,
    CustomersBalance,
    DocumentUploadSession,
    Entity,
    Permission,
    TransactionDocument,
    Trx,
)
from app.services.ReceiptDeletionService import ReceiptDeletionService


class FakeStorage:
    def __init__(self, fail=False):
        self.deleted = []
        self.fail = fail

    def delete(self, key):
        if self.fail:
            raise ClientError({"Error": {"Code": "500", "Message": "boom"}}, "DeleteObject")
        self.deleted.append(key)


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'deletion.db'}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    monkeypatch.setattr(validate_trx, "SessionLocal", Session)
    db = Session()
    entity = Entity(name="Entidad", mail="e@test", status="enabled")
    other_entity = Entity(name="Otra", mail="o@test", status="enabled")
    currency = Currency(name="ARS")
    perm = Permission(level="client", hierarchy=1)
    db.add_all([entity, other_entity, currency, perm]); db.flush()
    client = Clients(first_name="C", last_name="C", email="c@test", hashed_password="h", perm_id=perm.id, entity_id=entity.id)
    db.add(client); db.flush()
    balance = CustomersBalance(client_id=client.id, balance_amount=100, fee_percentage=2, balance_currency_id=currency.id)
    session = DocumentUploadSession(
        id="session-1",
        entity_id=entity.id,
        actor_id=1,
        actor_type="user",
        status="committed",
        expires_at=datetime.datetime(2030, 1, 1, tzinfo=datetime.timezone.utc),
    )
    db.add_all([balance, session]); db.commit()
    yield {"db": db, "Session": Session, "entity": entity, "other_entity": other_entity, "balance": balance, "client": client}
    db.close()
    engine.dispose()


def add_trx(ctx, status="pendiente", trx_id="T-1", entity=None, with_document=True, document_status="active"):
    entity_id = (entity or ctx["entity"]).id
    trx = Trx(
        trx_id=trx_id,
        receptor_cbu="0150000000000000000001",
        entity_id=entity_id,
        client_id=ctx["client"].id,
        amount=1000,
        date=datetime.datetime(2026, 11, 28, 15, 0),
        status=status,
        account_id=ctx["balance"].id,
        file_sha256="a" * 64,
        receipt_fingerprint="b" * 64,
    )
    ctx["db"].add(trx); ctx["db"].flush()
    if with_document:
        ctx["db"].add(
            TransactionDocument(
                id=f"doc-{trx_id}",
                upload_session_id="session-1",
                client_document_id=f"client-{trx_id}",
                trx_id=trx.id,
                entity_id=entity_id,
                staging_key=f"staging/{entity_id}/session-1/doc-{trx_id}",
                object_key=f"documents/{entity_id}/doc-{trx_id}",
                original_name="comprobante.pdf",
                mime_type="application/pdf",
                size_bytes=10,
                sha256="a" * 64,
                status=document_status,
            )
        )
    ctx["db"].commit()
    return trx.id


def service(ctx, storage=None, entity=None):
    return ReceiptDeletionService(
        ctx["db"],
        {"id": 1, "entity_id": (entity or ctx["entity"]).id},
        storage=storage or FakeStorage(),
    )


def _counts(ctx):
    db = ctx["Session"]()
    try:
        return db.query(Trx).count(), db.query(TransactionDocument).count()
    finally:
        db.close()


@pytest.mark.parametrize("initial_status", ["pendiente", "vencida", "repetido"])
def test_hard_deletes_rows_and_s3_object(ctx, initial_status):
    trx_id = add_trx(ctx, status=initial_status)
    storage = FakeStorage()

    result = service(ctx, storage).delete(trx_id)

    assert result == {"id": trx_id, "trx_id": "T-1", "deleted": True, "storage_deleted": True}
    assert _counts(ctx) == (0, 0)
    assert storage.deleted == [f"documents/{ctx['entity'].id}/doc-T-1"]


def test_reconciled_receipt_is_rejected(ctx):
    trx_id = add_trx(ctx, status="conciliado")
    storage = FakeStorage()

    with pytest.raises(HTTPException) as exc:
        service(ctx, storage).delete(trx_id)

    assert exc.value.status_code == 409
    assert _counts(ctx) == (1, 1)
    assert storage.deleted == []


def test_receipt_with_reconciled_at_is_rejected(ctx):
    trx_id = add_trx(ctx, status="pendiente")
    ctx["db"].query(Trx).filter(Trx.id == trx_id).update(
        {Trx.reconciled_at: datetime.datetime(2026, 12, 1, tzinfo=datetime.timezone.utc)}
    )
    ctx["db"].commit()

    with pytest.raises(HTTPException) as exc:
        service(ctx).delete(trx_id)

    assert exc.value.status_code == 409
    assert _counts(ctx) == (1, 1)


def test_other_entity_receipt_is_not_found(ctx):
    trx_id = add_trx(ctx, entity=ctx["other_entity"])

    with pytest.raises(HTTPException) as exc:
        service(ctx).delete(trx_id)

    assert exc.value.status_code == 404
    assert _counts(ctx) == (1, 1)


def test_missing_receipt_is_not_found(ctx):
    with pytest.raises(HTTPException) as exc:
        service(ctx).delete(999)

    assert exc.value.status_code == 404


def test_receipt_without_document_is_deleted(ctx):
    trx_id = add_trx(ctx, with_document=False)
    storage = FakeStorage()

    service(ctx, storage).delete(trx_id)

    assert _counts(ctx) == (0, 0)
    assert storage.deleted == []


def test_already_purged_document_skips_s3(ctx):
    trx_id = add_trx(ctx, document_status="deleted")
    storage = FakeStorage()

    service(ctx, storage).delete(trx_id)

    assert _counts(ctx) == (0, 0)
    assert storage.deleted == []


def test_s3_failure_keeps_database_deletion(ctx):
    trx_id = add_trx(ctx)

    result = service(ctx, FakeStorage(fail=True)).delete(trx_id)

    assert _counts(ctx) == (0, 0)
    assert result["storage_deleted"] is False


def test_deletion_frees_receipt_fingerprints_for_reupload(ctx):
    trx_id = add_trx(ctx)
    service(ctx).delete(trx_id)

    add_trx(ctx, trx_id="T-2")

    assert _counts(ctx) == (1, 1)


def test_job_does_not_reconcile_a_deleted_receipt(ctx):
    trx_id = add_trx(ctx)
    service(ctx).delete(trx_id)

    updated = validate_trx.update_trx_status(
        trx_id="T-1",
        new_status="conciliado",
        customer_balance_id=ctx["balance"].id,
        trx_amount=1000,
        fee_percentage=2,
    )

    assert updated is False
    ctx["db"].expire_all()
    assert ctx["db"].get(CustomersBalance, ctx["balance"].id).balance_amount == 100
