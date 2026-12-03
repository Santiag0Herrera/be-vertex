import datetime

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.jobs import validate_trx
from app.models import Base, Clients, Currency, CustomersBalance, Entity, Permission, Trx
from app.services.ManualReconciliationService import ManualReconciliationService


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'manual.db'}")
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
    db.add(balance); db.commit()
    yield {"db": db, "entity": entity, "other_entity": other_entity, "balance": balance, "client": client}
    db.close()
    engine.dispose()


def add_trx(ctx, status="pendiente", trx_id="T-1", entity=None):
    trx = Trx(
        trx_id=trx_id,
        receptor_cbu="0150000000000000000001",
        entity_id=(entity or ctx["entity"]).id,
        client_id=ctx["client"].id,
        amount=1000,
        date=datetime.datetime(2026, 11, 28, 15, 0),
        status=status,
        account_id=ctx["balance"].id,
    )
    ctx["db"].add(trx); ctx["db"].commit()
    return trx.id


def service(ctx):
    return ManualReconciliationService(ctx["db"], {"id": 1, "entity_id": ctx["entity"].id})


@pytest.mark.parametrize("initial_status", ["pendiente", "vencida"])
def test_reconciles_like_the_job(ctx, initial_status):
    trx_id = add_trx(ctx, status=initial_status)

    result = service(ctx).reconcile(trx_id)

    assert result["status"] == "conciliado"
    assert result["reconciled_at"] is not None
    assert result["applied_fee_percentage"] == 2
    assert result["fee_amount"] == 20
    db = ctx["db"]
    db.expire_all()
    balance = db.get(CustomersBalance, ctx["balance"].id)
    assert balance.balance_amount == 100 + 980
    assert balance.fee_amount == 20
    assert db.get(Trx, trx_id).document_fingerprint is None


@pytest.mark.parametrize("initial_status", ["conciliado", "repetido"])
def test_rejects_other_statuses(ctx, initial_status):
    trx_id = add_trx(ctx, status=initial_status)

    with pytest.raises(HTTPException) as error:
        service(ctx).reconcile(trx_id)

    assert error.value.status_code == 409
    ctx["db"].expire_all()
    assert ctx["db"].get(CustomersBalance, ctx["balance"].id).balance_amount == 100


def test_cannot_reconcile_twice(ctx):
    trx_id = add_trx(ctx)
    service(ctx).reconcile(trx_id)

    with pytest.raises(HTTPException) as error:
        service(ctx).reconcile(trx_id)

    assert error.value.status_code == 409
    ctx["db"].expire_all()
    assert ctx["db"].get(CustomersBalance, ctx["balance"].id).balance_amount == 1080


def test_other_entity_transaction_not_found(ctx):
    trx_id = add_trx(ctx, entity=ctx["other_entity"])

    with pytest.raises(HTTPException) as error:
        service(ctx).reconcile(trx_id)

    assert error.value.status_code == 404


def test_disabled_balance_rejected(ctx):
    trx_id = add_trx(ctx)
    ctx["balance"].enabled = False
    ctx["db"].commit()

    with pytest.raises(HTTPException) as error:
        service(ctx).reconcile(trx_id)

    assert error.value.status_code == 409


def test_job_still_only_updates_pending(ctx):
    trx_id = add_trx(ctx, status="vencida")

    assert not validate_trx.update_trx_status(
        trx_id="T-1",
        new_status="conciliado",
        customer_balance_id=ctx["balance"].id,
        trx_amount=1000,
        fee_percentage=2,
    )
    ctx["db"].expire_all()
    assert ctx["db"].get(Trx, trx_id).status == "vencida"
