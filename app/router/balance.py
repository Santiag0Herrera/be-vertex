from typing import Annotated
from sqlalchemy.orm import Session
from starlette import status
from fastapi import APIRouter, Depends, Query
from app.db.database import get_db
from app.services.auth_service import require_admin_user, require_client, require_internal_user
from app.services.DBService import DBService 
from app.schemas.customerBalance import CustomerBalanceCreateRequest, FeeWithdrawalRequest

router = APIRouter(
  prefix='/balance',
  tags=['Customers Balance']
)

db_dependency = Annotated[Session, Depends(get_db)]
internal_dependency = Annotated[dict, Depends(require_internal_user)]
admin_dependency = Annotated[dict, Depends(require_admin_user)]
client_dependency = Annotated[dict, Depends(require_client)]

@router.get("/all", status_code=status.HTTP_200_OK)
async def get_all_clients_balance(db: db_dependency, user: internal_dependency):
  db_service = DBService(db=db, req_user=user)
  balance_model = db_service.balance.get_all()
  return balance_model


@router.get("/detail")
async def get_balance_by_client_id(
  db: db_dependency,
  user: internal_dependency,
  account_id: int,
  page: int = Query(0, ge=0),
  recordsPerPage: int = Query(10, gt=0, le=100),
):
  db_service = DBService(db=db, req_user=user)
  return db_service.balance.get_all_movements(
    account_id=account_id,
    page=page,
    records_per_page=recordsPerPage,
  )


@router.get("/client/all", status_code=status.HTTP_200_OK)
async def get_authenticated_client_balances(db: db_dependency, user: client_dependency):
  db_service = DBService(db=db, req_user=user)
  return db_service.balance.get_client_balances()


@router.get("/client/detail", status_code=status.HTTP_200_OK)
async def get_authenticated_client_balance_movements(
  db: db_dependency,
  user: client_dependency,
  account_id: int = Query(..., gt=0),
  page: int = Query(0, ge=0),
  recordsPerPage: int = Query(10, gt=0, le=100),
):
  db_service = DBService(db=db, req_user=user)
  return db_service.balance.get_client_balance_movements(
    account_id=account_id,
    page=page,
    records_per_page=recordsPerPage,
  )


@router.post("/create")
async def create_new_balance_account(
  db: db_dependency, 
  user: admin_dependency,
  customer_balance_request: CustomerBalanceCreateRequest
):
  db_service = DBService(db=db, req_user=user)
  new_balance_request = db_service.balance.create(
    customer_balance_request=customer_balance_request
  )
  return new_balance_request

@router.put("/update-fee")
async def update_fee_percentage(
  db: db_dependency, 
  user: internal_dependency,
  balance_id: int,
  new_fee_percentage: float = Query(..., ge=0, le=100)
):
  db_service = DBService(db=db, req_user=user)
  update_fee_response = db_service.balance.update_fee_percentage(
    balance_id=balance_id,
    new_fee_percentage=new_fee_percentage
  )
  return update_fee_response


@router.delete("/delete", status_code=status.HTTP_200_OK)
async def delete_balance(
  db: db_dependency,
  user: internal_dependency,
  balance_id: int
):
  db_service = DBService(db=db, req_user=user)
  return db_service.balance.delete(balance_id=balance_id)


@router.post("/withdraw-fee", status_code=status.HTTP_201_CREATED)
async def withdraw_fee(
  db: db_dependency,
  user: internal_dependency,
  withdrawal_request: FeeWithdrawalRequest
):
  db_service = DBService(db=db, req_user=user)
  return db_service.balance.withdraw_fee(withdrawal_request)


@router.get("/fee-withdrawals", status_code=status.HTTP_200_OK)
async def get_fee_withdrawals(
  db: db_dependency,
  user: internal_dependency,
  balance_id: int
):
  db_service = DBService(db=db, req_user=user)
  return db_service.balance.get_fee_withdrawals(balance_id)
