from datetime import datetime

from fastapi.encoders import jsonable_encoder
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models import (
    Base,
    Clients,
    Currency,
    CustomersBalance,
    Entity,
    Permission,
    Trx,
    Users,
)
from app.services.TransactionsService import TransactionsService


def _seed_transactions():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    permission = Permission(level="admin", hierarchy=1)
    currency = Currency(name="ARS")
    entity = Entity(name="Entidad", mail="entidad-dates@example.com", status="enabled")
    db.add_all([permission, currency, entity])
    db.flush()
    user = Users(
        first_name="Usuario",
        last_name="Prueba",
        email="usuario-dates@example.com",
        hashed_password="hash",
        perm_id=permission.id,
        entity_id=entity.id,
    )
    client = Clients(
        first_name="Cliente",
        last_name="Prueba",
        email="cliente-dates@example.com",
        hashed_password="hash",
        perm_id=permission.id,
        entity_id=entity.id,
    )
    db.add_all([user, client])
    db.flush()
    account = CustomersBalance(client_id=client.id, balance_currency_id=currency.id)
    db.add(account)
    db.flush()
    for trx_id, moment in (
        ("DATE-BEFORE", datetime(2026, 12, 17, 23, 59)),
        ("DATE-MORNING", datetime(2026, 12, 18, 0, 0)),
        ("DATE-EVENING", datetime(2026, 12, 19, 18, 30)),
        ("DATE-AFTER", datetime(2026, 12, 20, 0, 1)),
    ):
        db.add(
            Trx(
                trx_id=trx_id,
                emisor_name="Emisor",
                emisor_cuit="20123456789",
                receptor_cuit="30999999991",
                receptor_cbu="0" * 22,
                entity_id=entity.id,
                amount=100,
                date=moment,
                status="pendiente",
                account_id=account.id,
            )
        )
    db.commit()
    return db, {"id": user.id, "entity_id": entity.id}


def test_get_all_date_to_includes_the_whole_selected_day():
    db, user = _seed_transactions()

    response = TransactionsService(db, user).get_all(
        dateFrom="2026-12-18",
        dateTo="2026-12-19",
    )

    transactions = jsonable_encoder(response["result"]["transactions"])
    assert sorted(trx["trx_id"] for trx in transactions) == [
        "DATE-EVENING",
        "DATE-MORNING",
    ]
    db.close()
