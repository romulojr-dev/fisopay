from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

MAX_AMOUNT = 100_000_000_000  # ₱1,000,000,000.00 in centavos

# Integer centavos. strict=True rejects floats (150.75), numeric strings ("15075") and booleans.
Amount = Annotated[int, Field(strict=True, ge=1, le=MAX_AMOUNT)]
AccountId = Annotated[int, Field(strict=True, ge=1)]


class CreateAccountRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    owner_name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
    ]


class AccountOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    owner_name: str
    balance: int
    currency: str
    created_at: datetime


class BalanceOut(BaseModel):
    account_id: int
    balance: int
    currency: str


class DepositRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account_id: AccountId
    amount: Amount


class TransferRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    from_account_id: AccountId
    to_account_id: AccountId
    amount: Amount


class EntryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    account_id: int
    amount: int


class TransactionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    type: str
    status: str
    reverses_transaction_id: int | None
    created_at: datetime
    entries: list[EntryOut]


class StatementLineOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    transaction_id: int
    transaction_type: str
    amount: int
    created_at: datetime


class StatementOut(BaseModel):
    account_id: int
    entries: list[StatementLineOut]
    next_cursor: str | None
