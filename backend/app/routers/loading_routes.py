"""装车页与发运核销路由：按确认包装箱导出装车页、扫码、补印、过磅交接。"""
from __future__ import annotations

import csv
import io
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.services.loading import loading_service

router = APIRouter(prefix="/api/loading", tags=["装车核销"])


class BoxPayload(BaseModel):
    packing_id: int
    box_no: str
    batch_no: str = ""
    net_weight: float | None = None
    operator: str = ""
    request_id: str = ""


class SheetPayload(BaseModel):
    packing_id: int
    shipment_id: int | None = None
    page_no: str | None = None
    handover_page_no: str | None = None
    box_ids: list[int] | None = None
    box_nos: list[str] | None = None
    operator: str = ""
    request_id: str = ""


class DownloadPayload(BaseModel):
    shipment_id: int | None = None
    box_ids: list[int] | None = None
    box_nos: list[str] | None = None
    operator: str = ""
    request_id: str = ""


class AttachPayload(BaseModel):
    shipment_id: int


class ScanPayload(BaseModel):
    box_no: str
    shipment_id: int | None = None
    version: int | None = None
    operator: str = ""
    request_id: str = ""


class SubmitPayload(BaseModel):
    shipment_id: int
    box_nos: list[str] | None = None
    version: int | None = None
    operator: str = ""
    request_id: str = ""


class MisprintPayload(BaseModel):
    box_no: str
    reason: str = "箱号错印"
    reported_by: str = ""
    request_id: str = ""


class ReprintCompletePayload(BaseModel):
    new_box_no: str
    operator: str = ""
    request_id: str = ""


class HandoverPayload(BaseModel):
    shipment_id: int
    page_no: str | None = None
    box_nos: list[str] | None = None
    gross_weight: float | None = None
    tare_weight: float | None = None
    operator: str = ""
    handover_page_no: str | None = None
    request_id: str = ""


class VoidPayload(BaseModel):
    reason: str = Field(default="现场作废")


def _call(fn, *args, **kwargs) -> Any:
    try:
        return fn(*args, **kwargs)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/packings")
def list_packings() -> dict[str, Any]:
    return {"ok": True, "items": loading_service.list_confirmable_packings()}


@router.get("/boxes")
def list_boxes(
    packing_id: int | None = Query(default=None),
    batch_no: str | None = Query(default=None),
    status: str | None = Query(default=None),
    page_no: str | None = Query(default=None),
) -> dict[str, Any]:
    return {
        "ok": True,
        "items": loading_service.list_boxes(
            packing_id=packing_id, batch_no=batch_no, status=status, page_no=page_no),
    }


@router.get("/boxes/{box_no}")
def get_box(box_no: str) -> dict[str, Any]:
    box = loading_service.get_box(box_no)
    if box is None:
        raise HTTPException(status_code=404, detail=f"箱 {box_no} 未登记")
    return {"ok": True, "box": box}


@router.post("/boxes")
def register_box(payload: BoxPayload) -> dict[str, Any]:
    box = _call(
        loading_service.register_box,
        payload.packing_id,
        payload.box_no,
        batch_no=payload.batch_no,
        net_weight=payload.net_weight,
        operator=payload.operator,
        request_id=payload.request_id,
    )
    return {"ok": True, "message": f"箱 {box['box_no']} 已登记", "box": box}


@router.get("/sheets")
def list_sheets(shipment_id: int | None = Query(default=None)) -> dict[str, Any]:
    return {"ok": True, "items": loading_service.list_sheets(shipment_id=shipment_id)}


@router.post("/sheets")
def create_sheet(payload: SheetPayload) -> dict[str, Any]:
    sheet = _call(
        loading_service.create_sheet,
        payload.packing_id,
        shipment_id=payload.shipment_id,
        page_no=payload.page_no,
        handover_page_no=payload.handover_page_no,
        box_ids=payload.box_ids,
        box_nos=payload.box_nos,
        operator=payload.operator,
        request_id=payload.request_id,
    )
    return {"ok": True, "message": f"装车页 {sheet['page_no']} 已生成", "sheet": sheet}


@router.get("/sheets/{page_no}")
def get_sheet(page_no: str, version: int | None = Query(default=None)) -> dict[str, Any]:
    return {"ok": True, "sheet": _call(loading_service.get_sheet, page_no, version)}


@router.get("/sheets/{page_no}/export")
def export_sheet(page_no: str, version: int | None = Query(default=None)) -> StreamingResponse:
    rows = _call(loading_service.export_sheet_rows, page_no, version)
    output = io.StringIO()
    output.write("﻿")
    writer = csv.writer(output, lineterminator="\n")
    headers = ["页号", "版本", "过磅交接页号", "行号", "箱号", "包装批",
               "批次号", "扫码状态", "核销状态", "打印依据"]
    writer.writerow(headers)
    for row in rows:
        writer.writerow([
            "'" + str(row.get(header, "")) if str(row.get(header, "")).startswith(("=", "+", "-", "@"))
            else row.get(header, "")
            for header in headers
        ])
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="loading-{page_no}.csv"'},
    )


@router.get("/sheets/{page_no}/status")
def sheet_status(page_no: str) -> dict[str, Any]:
    return {"ok": True, "status": _call(loading_service.page_status, page_no)}


@router.post("/sheets/{page_no}/download")
def download_sheet(page_no: str, payload: DownloadPayload) -> dict[str, Any]:
    sheet = _call(
        loading_service.download_sheet,
        page_no,
        shipment_id=payload.shipment_id,
        box_ids=payload.box_ids,
        box_nos=payload.box_nos,
        operator=payload.operator,
        request_id=payload.request_id,
    )
    return {"ok": True, "message": f"装车页 {page_no} 已重新下载", "sheet": sheet}


@router.post("/sheets/{page_no}/attach")
def attach_sheet(page_no: str, payload: AttachPayload) -> dict[str, Any]:
    sheet = _call(loading_service.attach_sheet, page_no, payload.shipment_id)
    return {"ok": True, "message": f"装车页 {page_no} 已关联发运单 {payload.shipment_id}",
            "sheet": sheet}


@router.post("/sheets/{page_no}/scan")
def scan_box(page_no: str, payload: ScanPayload) -> dict[str, Any]:
    return _call(
        loading_service.scan_box,
        page_no,
        payload.box_no,
        shipment_id=payload.shipment_id,
        version=payload.version,
        operator=payload.operator,
        request_id=payload.request_id,
    )


@router.post("/sheets/{page_no}/submit")
def submit_sheet(page_no: str, payload: SubmitPayload) -> dict[str, Any]:
    return _call(
        loading_service.submit_sheet,
        page_no,
        payload.shipment_id,
        box_nos=payload.box_nos,
        version=payload.version,
        operator=payload.operator,
        request_id=payload.request_id,
    )


@router.post("/sheets/{page_no}/misprint")
def report_misprint(page_no: str, payload: MisprintPayload) -> dict[str, Any]:
    return _call(
        loading_service.report_misprint,
        page_no,
        payload.box_no,
        reason=payload.reason,
        reported_by=payload.reported_by,
        request_id=payload.request_id,
    )


@router.get("/reprints")
def list_reprints(
    page_no: str | None = Query(default=None),
    shipment_id: int | None = Query(default=None),
    status: str | None = Query(default=None),
) -> dict[str, Any]:
    return {
        "ok": True,
        "items": loading_service.list_reprints(
            page_no=page_no, shipment_id=shipment_id, status=status),
    }


@router.post("/reprints/{reprint_id}/complete")
def complete_reprint(reprint_id: int, payload: ReprintCompletePayload) -> dict[str, Any]:
    return _call(
        loading_service.complete_reprint,
        reprint_id,
        payload.new_box_no,
        operator=payload.operator,
        request_id=payload.request_id,
    )


@router.get("/writeoffs")
def list_writeoffs(
    shipment_id: int | None = Query(default=None),
    page_no: str | None = Query(default=None),
    box_no: str | None = Query(default=None),
) -> dict[str, Any]:
    return {
        "ok": True,
        "items": loading_service.list_writeoffs(
            shipment_id=shipment_id, page_no=page_no, box_no=box_no),
    }


@router.get("/submissions")
def list_submissions(shipment_id: int | None = Query(default=None)) -> dict[str, Any]:
    return {"ok": True, "items": loading_service.list_submissions(shipment_id=shipment_id)}


@router.get("/handovers")
def list_handovers(shipment_id: int | None = Query(default=None)) -> dict[str, Any]:
    return {"ok": True, "items": loading_service.list_handovers(shipment_id=shipment_id)}


@router.post("/handovers")
def create_handover(payload: HandoverPayload) -> dict[str, Any]:
    return _call(
        loading_service.create_handover,
        payload.shipment_id,
        page_no=payload.page_no,
        box_nos=payload.box_nos,
        gross_weight=payload.gross_weight,
        tare_weight=payload.tare_weight,
        operator=payload.operator,
        handover_page_no=payload.handover_page_no,
        request_id=payload.request_id,
    )


@router.post("/handovers/{handover_id}/void")
def void_handover(handover_id: int, payload: VoidPayload) -> dict[str, Any]:
    handover = _call(loading_service.void_handover, handover_id, payload.reason)
    return {"ok": True, "message": f"过磅交接 {handover_id} 已作废", "handover": handover}


@router.get("/shipments/{shipment_id}/workbench")
def shipment_workbench(shipment_id: int) -> dict[str, Any]:
    return {"ok": True, "workbench": _call(loading_service.shipment_workbench, shipment_id)}


@router.get("/shipments/{shipment_id}/verify")
def verify_shipment(shipment_id: int) -> dict[str, Any]:
    return {"ok": True, "verify": _call(loading_service.verify_shipment, shipment_id)}
