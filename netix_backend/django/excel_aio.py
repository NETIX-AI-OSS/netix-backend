"""adrf counterpart of the xlsx export core, for services whose read routes are async (requires both extras)."""

from __future__ import annotations

from typing import Any

from adrf.mixins import ListModelMixin as AsyncListModelMixin
from adrf.viewsets import GenericViewSet as AsyncGenericViewSet
from asgiref.sync import async_to_sync, sync_to_async
from drf_excel.mixins import XLSXFileMixin
from drf_spectacular.utils import extend_schema
from rest_framework.request import Request
from rest_framework.response import Response

from netix_backend.django.excel import ExcelExportMixin
from netix_backend.django.schema import XLSX_BINARY_RESPONSE, XlsxExportAutoSchema

__all__ = ["AsyncExcelViewSet"]


# adrf routes GET to alist, so the response override has to sit on the async handler.
class AsyncExcelViewSet(ExcelExportMixin, XLSXFileMixin, AsyncListModelMixin, AsyncGenericViewSet):
    schema = XlsxExportAutoSchema()

    @extend_schema(responses={200: XLSX_BINARY_RESPONSE})
    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return async_to_sync(self.alist)(request, *args, **kwargs)

    @extend_schema(responses={200: XLSX_BINARY_RESPONSE})
    async def alist(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        # drf-excel's renderer walks the serialized page synchronously, so the whole list runs in one hop.
        response: Response = await sync_to_async(super().list, thread_sensitive=True)(request, *args, **kwargs)
        return response
