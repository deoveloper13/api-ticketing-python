"""Skema Pydantic v2 standar untuk envelope respons sesuai API_CONTRACT.md."""

from typing import Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict

T = TypeVar("T")


class ApiSchema(BaseModel):
    """Base schema Pydantic v2 dengan from_attributes=True untuk serialisasi ORM."""

    model_config = ConfigDict(from_attributes=True)


class PaginationMeta(BaseModel):
    """Metadata pagination standar untuk seluruh endpoint list."""

    page: int
    per_page: int
    total_items: int
    total_pages: int


class SuccessResponse(BaseModel, Generic[T]):
    """Envelope sukses untuk respons objek tunggal."""

    status: Literal["success"] = "success"
    message: str
    data: T


class PaginatedResponse(BaseModel, Generic[T]):
    """Envelope sukses untuk respons daftar berhalaman (paginated)."""

    status: Literal["success"] = "success"
    message: str
    data: list[T]
    meta: PaginationMeta


class ErrorItem(BaseModel):
    """Detail error per field (digunakan untuk error validasi 422)."""

    field: str
    message: str


class ErrorResponse(BaseModel):
    """Envelope error seragam sesuai .agent/rules/api-contract.md."""

    detail: str
    code: str
    errors: list[ErrorItem] = []


class ApiInfoData(BaseModel):
    """Payload respons endpoint root GET /."""

    name: str
    version: str


class HealthData(BaseModel):
    """Payload respons endpoint GET /api/v1/health."""

    api: str
    database: str
    redis: str
    pg_provider: str
