"""装车页与发运核销领域服务。

业务链路：
1. 包装规格确认后登记独立箱（箱号）——未确认包装的箱不能进入装车页。
2. 按确认箱生成装车页：页号 + 每箱一行，另带本车过磅交接页号。
3. 发运工作台保存实际装车页关联；扫码后提交才生成装车核销记录。
4. 同一只箱只能核销一次，重新下载/重传同一张页不会让旧箱再次占用装车位置。
5. 箱号错印：保留旧版本已核销箱号和打印依据；未核销错印箱单独留补印记录。
6. 整车过磅交接只有一张有效单，箱组必须对应最终核销箱组。
"""
from __future__ import annotations

import copy
from datetime import datetime, timezone
from typing import Any

from app.store import store

# 箱状态
BOX_PENDING = "待确认"
BOX_READY = "已确认待装车"
BOX_SCANNED = "已扫码待提交"
BOX_WRITTEN = "已核销"
BOX_MISPRINT = "错印待补印"
BOX_VOID = "已作废"

# 装车页状态
SHEET_READY = "待装车"
SHEET_LOADING = "装车中"
SHEET_MISPRINT = "待补印"
SHEET_PARTIAL = "部分交接"
SHEET_DONE = "已办结"

# 补印状态
REPRINT_PENDING = "待补印"
REPRINT_DONE = "已补印"
REPRINT_STOPPED = "已核销不补位"

# 可继续扫码/核销的箱状态
ACTIVE_BOX_STATUS = {BOX_READY, BOX_SCANNED}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _next_id(rows: dict[int, dict[str, Any]]) -> int:
    return max(rows, default=0) + 1


def _box_key(box_no: str) -> str:
    return str(box_no or "").strip()


class LoadingService:
    """装车页、扫码、核销、补印与过磅交接的唯一业务入口。"""

    def __init__(self) -> None:
        self.reset()

    # ── 生命周期 ──

    def reset(self) -> None:
        """只清本领域数据，不动公共 store，方便测试与演示复位。"""
        self._boxes: dict[int, dict[str, Any]] = {}
        self._sheets: dict[str, dict[str, Any]] = {}
        self._writeoffs: dict[int, dict[str, Any]] = {}
        self._submissions: dict[int, dict[str, Any]] = {}
        self._scans: dict[int, dict[str, Any]] = {}
        self._reprints: dict[int, dict[str, Any]] = {}
        self._handovers: dict[int, dict[str, Any]] = {}
        self._idempotency: dict[str, dict[str, Any]] = {}
        self._sheet_seq = 0
        self._writeoff_seq = 0
        self._submission_seq = 0
        self._scan_seq = 0
        self._reprint_seq = 0
        self._handover_seq = 0

    # ── 包装批与箱登记 ──

    def list_confirmable_packings(self) -> list[dict[str, Any]]:
        """列出已确认包装规格及其箱数量，供装车页选择。"""
        result = []
        for row in store.rows("packing"):
            if row.get("status") != "已确认":
                continue
            boxes = [b for b in self._boxes.values() if int(b["packing_id"]) == int(row["id"])]
            result.append({
                "packing_id": int(row["id"]),
                "登记编号": row.get("登记编号", ""),
                "包装形式": row.get("包装形式", ""),
                "净含量": row.get("净含量", ""),
                "批次号": row.get("批次号", ""),
                "box_count": len(boxes),
                "ready_count": sum(1 for b in boxes if b["status"] == BOX_READY),
            })
        return result

    def register_box(
        self,
        packing_id: int,
        box_no: str,
        *,
        batch_no: str = "",
        net_weight: float | str | None = None,
        operator: str = "",
        request_id: str = "",
    ) -> dict[str, Any]:
        """登记一只实际确认包装箱。包装批必须已确认，箱号全局唯一。"""
        cached = self._check_request(request_id)
        if cached is not None:
            return cached

        packing = store.find("packing", int(packing_id))
        if packing is None:
            raise ValueError(f"包装批 {packing_id} 不存在")
        if packing.get("status") != "已确认":
            raise ValueError("包装批尚未确认，未确认箱不能登记装车")

        box_no = _box_key(box_no)
        if not box_no:
            raise ValueError("箱号不能为空")
        for box in self._boxes.values():
            if box["box_no"] == box_no:
                raise ValueError(f"箱号 {box_no} 已存在，不能重复登记")

        box = {
            "id": _next_id(self._boxes),
            "box_no": box_no,
            "packing_id": int(packing_id),
            "batch_no": batch_no or str(packing.get("批次号", "") or ""),
            "net_weight": net_weight,
            "status": BOX_READY,
            "page_no": None,
            "sheet_version": None,
            "writeoff_id": None,
            "reprint_of": None,
            "replacement_box_id": None,
            "operator": operator,
            "created_at": _now(),
        }
        self._boxes[box["id"]] = box
        store.log_event("loading", box["id"], "register_box",
                        {"box_no": box_no, "packing_id": packing_id})
        return self._record_request(request_id, copy.deepcopy(box))

    def get_box(self, box_no: str) -> dict[str, Any] | None:
        box_no = _box_key(box_no)
        for box in self._boxes.values():
            if box["box_no"] == box_no:
                return copy.deepcopy(box)
        return None

    def list_boxes(
        self,
        *,
        packing_id: int | None = None,
        batch_no: str | None = None,
        status: str | None = None,
        page_no: str | None = None,
    ) -> list[dict[str, Any]]:
        rows = list(self._boxes.values())
        if packing_id is not None:
            rows = [r for r in rows if int(r["packing_id"]) == int(packing_id)]
        if batch_no:
            rows = [r for r in rows if r.get("batch_no") == batch_no]
        if status:
            rows = [r for r in rows if r.get("status") == status]
        if page_no:
            rows = [r for r in rows if r.get("page_no") == page_no]
        return [copy.deepcopy(r) for r in sorted(rows, key=lambda r: (r["created_at"], r["id"]))]

    def confirmed_boxes(self, packing_id: int) -> list[dict[str, Any]]:
        """包装批下可装车的独立箱；未确认箱（不在本表）不会出现。"""
        return [
            b for b in self.list_boxes(packing_id=packing_id)
            if b["status"] in ACTIVE_BOX_STATUS
        ]

    # ── 装车页 ──

    def create_sheet(
        self,
        packing_id: int,
        *,
        shipment_id: int | None = None,
        page_no: str | None = None,
        handover_page_no: str | None = None,
        box_ids: list[int] | None = None,
        box_nos: list[str] | None = None,
        operator: str = "",
        request_id: str = "",
    ) -> dict[str, Any]:
        """按确认包装箱生成装车页；同一页号再次生成即追加新版本。"""
        cached = self._check_request(request_id)
        if cached is not None:
            return cached

        packing = store.find("packing", int(packing_id))
        if packing is None:
            raise ValueError(f"包装批 {packing_id} 不存在")
        if packing.get("status") != "已确认":
            raise ValueError("包装批尚未确认，不能导出装车页")

        if page_no:
            page_no = str(page_no).strip()
            if page_no in self._sheets:
                existing = self._sheets[page_no]
                if int(existing["packing_id"]) != int(packing_id):
                    raise ValueError(
                        f"装车页 {page_no} 已属于包装批 {existing['packing_id']}，"
                        "不能用同一页号重传其他包装批的箱"
                    )
                # 已存在同页号：按重新下载处理，防止旧箱重复占位
                return self.download_sheet(
                    page_no, shipment_id=shipment_id, operator=operator,
                    box_ids=box_ids, box_nos=box_nos, request_id=request_id,
                )
        else:
            self._sheet_seq += 1
            page_no = f"LOAD-{int(packing_id):03d}-{self._sheet_seq:04d}"
            while page_no in self._sheets:
                self._sheet_seq += 1
                page_no = f"LOAD-{int(packing_id):03d}-{self._sheet_seq:04d}"

        selected = self._select_boxes_for_new_sheet(packing_id, box_ids, box_nos)
        if not selected:
            raise ValueError("该包装批没有可装车的已确认箱，请先登记箱号")

        if shipment_id is not None:
            self._require_shipment(shipment_id)

        sheet = {
            "page_no": page_no,
            "packing_id": int(packing_id),
            "shipment_id": int(shipment_id) if shipment_id is not None else None,
            "handover_page_no": str(handover_page_no or page_no),
            "operator": operator,
            "created_at": _now(),
            "versions": {},
            "current_version": 0,
            "status": SHEET_READY,
        }
        self._sheets[page_no] = sheet
        self._add_version(sheet, selected, operator, reason="生成装车页")
        self._refresh_sheet_status(sheet)
        store.log_event("loading", 0, "create_sheet",
                        {"page_no": page_no, "packing_id": packing_id,
                         "shipment_id": shipment_id,
                         "box_nos": [b["box_no"] for b in selected]})
        return self._record_request(request_id, self.get_sheet(page_no))

    def download_sheet(
        self,
        page_no: str,
        *,
        shipment_id: int | None = None,
        operator: str = "",
        box_ids: list[int] | None = None,
        box_nos: list[str] | None = None,
        request_id: str = "",
    ) -> dict[str, Any]:
        """重新下载核销页：生成新版本，已核销箱不再出现在可装车行。"""
        cached = self._check_request(request_id)
        if cached is not None:
            return cached

        sheet = self._require_sheet(page_no)
        self._bind_sheet_shipment(sheet, shipment_id)

        candidates = self._boxes_for_page_download(sheet)
        if box_ids is not None or box_nos is not None:
            wanted_nos = {_box_key(n) for n in (box_nos or [])}
            wanted_ids = {int(i) for i in (box_ids or [])}
            candidates = [
                b for b in candidates
                if b["id"] in wanted_ids or b["box_no"] in wanted_nos
            ]
        # 二次下载不要改变已核销箱、已作废箱、待补印箱的状态
        selected = [b for b in candidates if b["status"] in ACTIVE_BOX_STATUS]
        self._add_version(sheet, selected, operator, reason="重新下载核销页")
        self._refresh_sheet_status(sheet)
        store.log_event("loading", 0, "download_sheet",
                        {"page_no": page_no, "version": sheet["current_version"],
                         "box_nos": [b["box_no"] for b in selected]})
        return self._record_request(request_id, self.get_sheet(page_no))

    def attach_sheet(self, page_no: str, shipment_id: int) -> dict[str, Any]:
        """发运工作台关联实际装车页；一张页只能关联一张发运单。"""
        self._require_shipment(shipment_id)
        sheet = self._require_sheet(page_no)
        self._bind_sheet_shipment(sheet, shipment_id)
        # 已核销箱若属于别的发运单，不允许把本页挂过来
        for box in self._boxes.values():
            if box.get("page_no") == page_no and box.get("writeoff_id"):
                writeoff = self._writeoffs.get(int(box["writeoff_id"]))
                if writeoff and int(writeoff["shipment_id"]) != int(shipment_id):
                    raise ValueError(
                        f"装车页 {page_no} 的箱 {box['box_no']} 已核销到发运单 "
                        f"{writeoff['shipment_id']}，不能改挂其他发运单"
                    )
        store.log_event("loading", 0, "attach_sheet",
                        {"page_no": page_no, "shipment_id": shipment_id})
        return self.get_sheet(page_no)

    def get_sheet(self, page_no: str, version: int | None = None) -> dict[str, Any]:
        sheet = self._require_sheet(page_no)
        return self._sheet_snapshot(sheet, version)

    def list_sheets(self, shipment_id: int | None = None) -> list[dict[str, Any]]:
        sheets = list(self._sheets.values())
        if shipment_id is not None:
            sheets = [s for s in sheets if s.get("shipment_id") == int(shipment_id)]
        return [self._sheet_snapshot(s) for s in sheets]

    def export_sheet_rows(self, page_no: str, version: int | None = None) -> list[dict[str, Any]]:
        snapshot = self.get_sheet(page_no, version)
        rows = []
        for row in snapshot["rows"]:
            rows.append({
                "页号": snapshot["page_no"],
                "版本": snapshot["version"],
                "过磅交接页号": snapshot["handover_page_no"],
                "行号": row["row_no"],
                "箱号": row["box_no"],
                "包装批": snapshot["packing_id"],
                "批次号": row.get("batch_no", ""),
                "扫码状态": row.get("scan_status", "未扫码"),
                "核销状态": row.get("writeoff_status", "未核销"),
                "打印依据": snapshot["print_basis"].get("打印时间", ""),
            })
        return rows

    # ── 扫码 ──

    def scan_box(
        self,
        page_no: str,
        box_no: str,
        *,
        shipment_id: int | None = None,
        version: int | None = None,
        operator: str = "",
        request_id: str = "",
    ) -> dict[str, Any]:
        """现场扫码：只标记已扫码，不生成核销记录。"""
        cached = self._check_request(request_id)
        if cached is not None:
            return cached

        sheet = self._require_sheet(page_no)
        self._bind_sheet_shipment(sheet, shipment_id)
        box = self._box_by_no(box_no)
        if box is None:
            raise ValueError(f"箱号 {box_no} 未登记")
        if box.get("page_no") != page_no:
            raise ValueError(f"箱 {box_no} 不在装车页 {page_no} 内")

        use_version = int(version) if version is not None else int(sheet["current_version"])
        version_data = sheet["versions"].get(use_version)
        if version_data is None:
            raise ValueError(f"装车页 {page_no} 不存在版本 {use_version}")
        row = self._find_row(version_data, box["id"])
        if row is None:
            raise ValueError(
                f"箱 {box_no} 不在装车页 {page_no} 版本 {use_version} 内，"
                "请重新下载后再扫码"
            )

        if box["status"] == BOX_WRITTEN:
            raise ValueError(f"箱 {box_no} 已核销，重新下载或重传不会恢复装车位置")
        if box["status"] == BOX_MISPRINT:
            raise ValueError(f"箱 {box_no} 已补报错印，需补印后再扫新箱号")
        if box["status"] == BOX_VOID:
            raise ValueError(f"箱 {box_no} 已作废，不能扫码")
        if box["status"] == BOX_SCANNED:
            scan = self._scans.get(int(box.get("scan_id") or 0))
            result = {
                "ok": True,
                "message": f"箱 {box_no} 已扫码，扫码行保持准确",
                "scan": copy.deepcopy(scan) if scan else None,
                "sheet": self.get_sheet(page_no),
            }
            return self._record_request(request_id, result)

        handover = self._valid_handover_for_shipment(sheet.get("shipment_id"))
        if handover is not None:
            raise ValueError(
                f"该车已有有效过磅交接 #{handover['id']}，现场只允许一次有效交接放车"
            )

        self._scan_seq += 1
        scan = {
            "id": self._scan_seq,
            "page_no": page_no,
            "version": use_version,
            "box_id": box["id"],
            "box_no": box_no,
            "shipment_id": sheet.get("shipment_id"),
            "operator": operator,
            "created_at": _now(),
            "result": "准确",
            "valid": True,
        }
        self._scans[scan["id"]] = scan
        box["status"] = BOX_SCANNED
        box["scan_id"] = scan["id"]
        row["scan_status"] = "已扫码"
        row["scan_id"] = scan["id"]
        self._refresh_sheet_status(sheet)
        store.log_event("loading", box["id"], "scan", {"page_no": page_no, "box_no": box_no})
        result = {
            "ok": True,
            "message": f"箱 {box_no} 已扫码，待提交核销",
            "scan": copy.deepcopy(scan),
            "sheet": self._sheet_snapshot(sheet),
        }
        return self._record_request(request_id, result)

    # ── 正式核销提交 ──

    def submit_sheet(
        self,
        page_no: str,
        shipment_id: int,
        *,
        box_nos: list[str] | None = None,
        version: int | None = None,
        operator: str = "",
        request_id: str = "",
    ) -> dict[str, Any]:
        """提交装车页：只有已扫码箱生成正式核销记录，未扫码箱不进入。"""
        cached = self._check_request(request_id)
        if cached is not None:
            return cached

        self._require_shipment(shipment_id)
        sheet = self._require_sheet(page_no)
        self._bind_sheet_shipment(sheet, int(shipment_id))
        handover = self._valid_handover_for_shipment(shipment_id)
        if handover is not None:
            raise ValueError(
                f"发运单 {shipment_id} 已有有效过磅交接 #{handover['id']}，不能再次提交核销"
            )

        use_version = int(version) if version is not None else int(sheet["current_version"])
        version_data = sheet["versions"].get(use_version)
        if version_data is None:
            raise ValueError(f"装车页 {page_no} 不存在版本 {use_version}")

        wanted = {_box_key(n) for n in (box_nos or [])}
        candidates: list[dict[str, Any]] = []
        excluded: list[dict[str, Any]] = []
        skipped_written: list[str] = []

        for box in self._boxes.values():
            if box.get("page_no") != page_no:
                continue
            if wanted and box["box_no"] not in wanted:
                continue
            if not wanted:
                # 未指定箱号：把该页所有已扫码待提交的箱都提交；未扫码箱绝不写入
                pass
            if box["status"] == BOX_WRITTEN:
                skipped_written.append(box["box_no"])
                continue
            if box["status"] == BOX_SCANNED:
                if self._find_row(version_data, box["id"]) is None:
                    excluded.append({"box_no": box["box_no"], "reason": "不在该页版本内"})
                    continue
                if self._find_any_valid_scan(page_no, box["id"]) is None:
                    excluded.append({"box_no": box["box_no"], "reason": "扫码行无效"})
                    continue
                candidates.append(box)
                continue
            if box["status"] == BOX_MISPRINT:
                excluded.append({"box_no": box["box_no"], "reason": "箱号错印待补印"})
            elif box["status"] == BOX_VOID:
                excluded.append({"box_no": box["box_no"], "reason": "箱已作废"})
            else:
                excluded.append({"box_no": box["box_no"], "reason": "未扫码，不能进入核销记录"})

        if not candidates:
            if skipped_written:
                return self._record_request(request_id, {
                    "ok": True,
                    "message": "所选箱均已核销，不重复生成核销记录",
                    "submission_id": None,
                    "writeoffs": [],
                    "skipped_written": skipped_written,
                    "excluded": excluded,
                })
            return self._record_request(request_id, {
                "ok": False,
                "message": "没有已扫码待提交的箱，未生成核销记录",
                "submission_id": None,
                "writeoffs": [],
                "excluded": excluded,
            })

        print_basis = copy.deepcopy(version_data["print_basis"])
        self._submission_seq += 1
        submission = {
            "id": self._submission_seq,
            "shipment_id": int(shipment_id),
            "page_no": page_no,
            "sheet_version": use_version,
            "box_nos": [b["box_no"] for b in candidates],
            "writeoff_ids": [],
            "operator": operator,
            "created_at": _now(),
            "打印依据": print_basis,
        }
        writeoffs = []
        for box in candidates:
            self._writeoff_seq += 1
            writeoff = {
                "id": self._writeoff_seq,
                "submission_id": submission["id"],
                "shipment_id": int(shipment_id),
                "page_no": page_no,
                "sheet_version": use_version,
                "box_id": box["id"],
                "box_no": box["box_no"],
                "packing_id": box["packing_id"],
                "batch_no": box.get("batch_no", ""),
                "operator": operator,
                "created_at": _now(),
                "打印依据": copy.deepcopy(print_basis),
                "handover_id": None,
            }
            self._writeoffs[writeoff["id"]] = writeoff
            submission["writeoff_ids"].append(writeoff["id"])
            writeoffs.append(copy.deepcopy(writeoff))
            box["status"] = BOX_WRITTEN
            box["writeoff_id"] = writeoff["id"]
            row = self._find_row(version_data, box["id"])
            if row is not None:
                row["writeoff_status"] = "已核销"
                row["writeoff_id"] = writeoff["id"]
            scan = self._find_any_valid_scan(page_no, box["id"])
            if scan:
                scan["submitted"] = True
                scan["writeoff_id"] = writeoff["id"]

        self._submissions[submission["id"]] = submission
        self._refresh_sheet_status(sheet)
        store.log_event("loading", submission["id"], "submit_writeoff", {
            "page_no": page_no, "shipment_id": shipment_id,
            "box_nos": submission["box_nos"],
        })
        result = {
            "ok": True,
            "message": f"装车页 {page_no} 已提交，生成 {len(writeoffs)} 条装车核销记录",
            "submission_id": submission["id"],
            "submission": copy.deepcopy(submission),
            "writeoffs": writeoffs,
            "skipped_written": skipped_written,
            "excluded": excluded,
            "sheet_status": sheet["status"],
        }
        return self._record_request(request_id, result)

    # ── 错印与补印 ──

    def report_misprint(
        self,
        page_no: str,
        box_no: str,
        *,
        reason: str,
        reported_by: str = "",
        request_id: str = "",
    ) -> dict[str, Any]:
        """仓管补报箱号错印：未核销箱挂独立补印记录，已核销箱保留原依据。"""
        cached = self._check_request(request_id)
        if cached is not None:
            return cached

        sheet = self._require_sheet(page_no)
        box = self._box_by_no(box_no)
        if box is None:
            raise ValueError(f"箱号 {box_no} 未登记")
        if box.get("page_no") != page_no:
            raise ValueError(f"箱 {box_no} 不在装车页 {page_no} 内")

        existing = self._pending_reprint_for_box(box["id"])
        if existing:
            return self._record_request(request_id, {
                "ok": True,
                "message": f"箱 {box_no} 已有待补印记录 #{existing['id']}",
                "reprint": copy.deepcopy(existing),
                "sheet": self.get_sheet(page_no),
            })

        if box["status"] == BOX_WRITTEN:
            # 已核销箱不因补印再占装车位置：旧箱号与打印依据原样保留
            store.log_event("loading", box["id"], "misprint_after_writeoff",
                            {"page_no": page_no, "box_no": box_no, "reason": reason})
            return self._record_request(request_id, {
                "ok": False,
                "message": (
                    f"箱 {box_no} 已核销，旧版本箱号和打印依据已保留，"
                    "不因补印第增加装车位置"
                ),
                "reprint": None,
                "sheet": self.get_sheet(page_no),
            })
        if box["status"] == BOX_VOID:
            raise ValueError(f"箱 {box_no} 已作废，不能再次补报")

        version_data = self._version_containing_box(sheet, box["id"]) or \
            sheet["versions"][int(sheet["current_version"])]
        print_basis = copy.deepcopy(version_data["print_basis"])

        self._reprint_seq += 1
        reprint = {
            "id": self._reprint_seq,
            "page_no": page_no,
            "sheet_version": version_data["version"],
            "box_id": box["id"],
            "old_box_no": box["box_no"],
            "new_box_no": None,
            "reason": reason,
            "reported_by": reported_by,
            "status": REPRINT_PENDING,
            "old_box_written_off": False,
            "replacement_box_id": None,
            "打印依据": print_basis,
            "created_at": _now(),
            "completed_at": None,
        }
        # 已经扫过但未提交的错印箱，原扫码行保留但标记无效
        scan = self._find_any_valid_scan(page_no, box["id"])
        if scan:
            scan["valid"] = False
            scan["invalid_reason"] = "箱号错印补印"
        box["status"] = BOX_MISPRINT
        box["reprint_id"] = reprint["id"]
        self._reprints[reprint["id"]] = reprint
        self._refresh_sheet_status(sheet)
        store.log_event("loading", box["id"], "report_misprint",
                        {"page_no": page_no, "box_no": box_no, "reason": reason})
        result = {
            "ok": True,
            "message": f"箱 {box_no} 已补报错印，等待实际补印",
            "reprint": copy.deepcopy(reprint),
            "sheet": self.get_sheet(page_no),
        }
        return self._record_request(request_id, result)

    def complete_reprint(
        self,
        reprint_id: int,
        new_box_no: str,
        *,
        operator: str = "",
        request_id: str = "",
    ) -> dict[str, Any]:
        """实际补印：旧错印箱作废并保留记录，新箱号进入同页后续下载。"""
        cached = self._check_request(request_id)
        if cached is not None:
            return cached

        reprint = self._reprints.get(int(reprint_id))
        if reprint is None:
            raise ValueError(f"补印记录 {reprint_id} 不存在")
        if reprint["status"] == REPRINT_DONE:
            return self._record_request(request_id, {
                "ok": True,
                "message": f"补印记录 {reprint_id} 已办结",
                "reprint": copy.deepcopy(reprint),
                "new_box": self.get_box(reprint["new_box_no"] or ""),
            })

        box = self._boxes.get(int(reprint["box_id"]))
        if box is None:
            raise ValueError("补印对应的旧箱不存在")

        if box["status"] == BOX_WRITTEN:
            # 补印前旧箱已被正式核销：保留已核销箱号和打印依据，不再生成新箱
            reprint["status"] = REPRINT_STOPPED
            reprint["old_box_written_off"] = True
            reprint["completed_at"] = _now()
            store.log_event("loading", box["id"], "reprint_stopped",
                            {"reprint_id": reprint_id, "box_no": box["box_no"]})
            return self._record_request(request_id, {
                "ok": False,
                "message": (
                    f"旧箱 {box['box_no']} 已核销，保留原箱号和打印依据，"
                    "不再补印新箱占用装车位置"
                ),
                "reprint": copy.deepcopy(reprint),
                "new_box": None,
            })
        if box["status"] == BOX_VOID:
            raise ValueError(f"旧箱 {box['box_no']} 已作废，补印记录无法重复完成")
        if box["status"] not in (BOX_MISPRINT, BOX_SCANNED, BOX_READY):
            raise ValueError(f"旧箱 {box['box_no']} 当前状态为「{box['status']}」，不能补印")

        new_box_no = _box_key(new_box_no)
        if not new_box_no:
            raise ValueError("补印新箱号不能为空")
        for other in self._boxes.values():
            if other["box_no"] == new_box_no:
                raise ValueError(f"补印新箱号 {new_box_no} 已存在")

        new_box = {
            "id": _next_id(self._boxes),
            "box_no": new_box_no,
            "packing_id": box["packing_id"],
            "batch_no": box.get("batch_no", ""),
            "net_weight": box.get("net_weight"),
            "status": BOX_READY,
            "page_no": reprint["page_no"],
            "sheet_version": None,
            "writeoff_id": None,
            "reprint_of": box["id"],
            "replacement_box_id": None,
            "operator": operator,
            "created_at": _now(),
            "补印来源": reprint["id"],
        }
        self._boxes[new_box["id"]] = new_box
        box["status"] = BOX_VOID
        box["replacement_box_id"] = new_box["id"]
        box["void_reason"] = "箱号错印补印"
        reprint["new_box_no"] = new_box_no
        reprint["replacement_box_id"] = new_box["id"]
        reprint["status"] = REPRINT_DONE
        reprint["old_box_written_off"] = False
        reprint["completed_at"] = _now()
        reprint["operator"] = operator
        sheet = self._sheets.get(reprint["page_no"])
        if sheet is not None:
            self._refresh_sheet_status(sheet)
        store.log_event("loading", box["id"], "complete_reprint",
                        {"reprint_id": reprint_id, "old_box_no": box["box_no"],
                         "new_box_no": new_box_no})
        result = {
            "ok": True,
            "message": f"箱 {box['box_no']} 已补印为 {new_box_no}，可从本页重新下载加入同车",
            "reprint": copy.deepcopy(reprint),
            "new_box": copy.deepcopy(new_box),
            "sheet": self.get_sheet(reprint["page_no"]),
        }
        return self._record_request(request_id, result)

    def list_reprints(
        self,
        *,
        page_no: str | None = None,
        shipment_id: int | None = None,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        rows = list(self._reprints.values())
        if page_no:
            rows = [r for r in rows if r["page_no"] == page_no]
        if status:
            rows = [r for r in rows if r["status"] == status]
        if shipment_id is not None:
            page_nos = {
                s["page_no"] for s in self._sheets.values()
                if s.get("shipment_id") == int(shipment_id)
            }
            rows = [r for r in rows if r["page_no"] in page_nos]
        return [copy.deepcopy(r) for r in sorted(rows, key=lambda r: r["id"])]

    # ── 过磅交接 ──

    def create_handover(
        self,
        shipment_id: int,
        *,
        page_no: str | None = None,
        box_nos: list[str] | None = None,
        gross_weight: float | str | None = None,
        tare_weight: float | str | None = None,
        operator: str = "",
        handover_page_no: str | None = None,
        request_id: str = "",
    ) -> dict[str, Any]:
        """整车过磅交接：只有一张有效单，箱组必须对应最终核销箱组。"""
        cached = self._check_request(request_id)
        if cached is not None:
            return cached

        self._require_shipment(shipment_id)
        existing = self._valid_handover_for_shipment(shipment_id)
        if existing is not None:
            return self._record_request(request_id, {
                "ok": False,
                "message": (
                    f"发运单 {shipment_id} 已有有效过磅交接 #{existing['id']}，"
                    "现场只允许一次有效交接放车"
                ),
                "handover": copy.deepcopy(existing),
            })

        sheet = None
        if page_no:
            sheet = self._require_sheet(page_no)
            self._bind_sheet_shipment(sheet, int(shipment_id))

        # 允许把已扫码未提交的箱在交接时一并正式核销（现场扫码行准确即可）
        wanted = {_box_key(n) for n in (box_nos or [])}
        auto_writeoffs: list[dict[str, Any]] = []
        for box in self._boxes.values():
            if wanted and box["box_no"] not in wanted:
                continue
            if box["status"] != BOX_SCANNED:
                continue
            box_sheet = self._sheets.get(str(box.get("page_no") or ""))
            if box_sheet is None:
                continue
            if page_no and box_sheet["page_no"] != page_no:
                continue
            # 一次发运只能核销自己装车页内的实物：页面必须已挂到本发运单
            if box_sheet.get("shipment_id") != int(shipment_id):
                continue
            version_data = box_sheet["versions"].get(int(box_sheet["current_version"]))
            if version_data is None or self._find_row(version_data, box["id"]) is None:
                continue
            print_basis = copy.deepcopy(version_data["print_basis"])
            self._writeoff_seq += 1
            writeoff = {
                "id": self._writeoff_seq,
                "submission_id": None,
                "shipment_id": int(shipment_id),
                "page_no": box_sheet["page_no"],
                "sheet_version": version_data["version"],
                "box_id": box["id"],
                "box_no": box["box_no"],
                "packing_id": box["packing_id"],
                "batch_no": box.get("batch_no", ""),
                "operator": operator,
                "created_at": _now(),
                "打印依据": print_basis,
                "handover_id": None,
                "来源": "过磅交接时补交扫码行",
            }
            self._writeoffs[writeoff["id"]] = writeoff
            box["status"] = BOX_WRITTEN
            box["writeoff_id"] = writeoff["id"]
            row = self._find_row(version_data, box["id"])
            if row is not None:
                row["writeoff_status"] = "已核销"
                row["writeoff_id"] = writeoff["id"]
            auto_writeoffs.append(copy.deepcopy(writeoff))

        final_writeoffs = [
            w for w in self._writeoffs.values() if int(w["shipment_id"]) == int(shipment_id)
        ]
        if not final_writeoffs:
            return self._record_request(request_id, {
                "ok": False,
                "message": "该发运单尚无已扫码核销箱，不能办理整车过磅交接",
                "handover": None,
            })

        if wanted:
            final_nos = {w["box_no"] for w in final_writeoffs}
            if wanted != final_nos:
                missing = sorted(final_nos - wanted)
                extra = sorted(wanted - final_nos)
                detail = []
                if missing:
                    detail.append(f"缺少最终核销箱：{'、'.join(missing)}")
                if extra:
                    detail.append(f"含未核销/无效箱：{'、'.join(extra)}")
                return self._record_request(request_id, {
                    "ok": False,
                    "message": "过磅交接箱组与最终核销箱组不一致；" + "；".join(detail),
                    "handover": None,
                    "final_box_nos": sorted(final_nos),
                })

        # 同一过磅交接页号只允许一次有效使用
        if handover_page_no:
            used = [
                h for h in self._handovers.values()
                if h.get("handover_page_no") == handover_page_no and h.get("valid")
            ]
            if used:
                return self._record_request(request_id, {
                    "ok": False,
                    "message": f"过磅交接页号 {handover_page_no} 已用于有效交接 #{used[0]['id']}",
                    "handover": copy.deepcopy(used[0]),
                })

        if sheet is None and final_writeoffs:
            page_nos = sorted({w["page_no"] for w in final_writeoffs})
            page_no = page_nos[0] if len(page_nos) == 1 else "、".join(page_nos)
            sheet = self._sheets.get(page_nos[0]) if len(page_nos) == 1 else None

        gross = self._to_float(gross_weight)
        tare = self._to_float(tare_weight)
        net = round(gross - tare, 3) if gross is not None and tare is not None else None
        if gross is not None and tare is not None and net < 0:
            raise ValueError("毛重不能小于皮重")

        self._handover_seq += 1
        handover = {
            "id": self._handover_seq,
            "shipment_id": int(shipment_id),
            "page_no": page_no,
            "handover_page_no": handover_page_no or (
                sheet["handover_page_no"] if sheet else None
            ),
            "box_ids": [w["box_id"] for w in sorted(final_writeoffs, key=lambda w: w["box_no"])],
            "box_nos": [w["box_no"] for w in sorted(final_writeoffs, key=lambda w: w["box_no"])],
            "box_count": len(final_writeoffs),
            "writeoff_ids": [w["id"] for w in sorted(final_writeoffs, key=lambda w: w["box_no"])],
            "gross_weight": gross,
            "tare_weight": tare,
            "net_weight": net,
            "operator": operator,
            "created_at": _now(),
            "valid": True,
            "voided": False,
            "void_reason": None,
        }
        for writeoff in final_writeoffs:
            writeoff["handover_id"] = handover["id"]
        self._handovers[handover["id"]] = handover
        if sheet is not None:
            self._refresh_sheet_status(sheet)
        store.log_event("loading", handover["id"], "handover", {
            "shipment_id": shipment_id, "box_nos": handover["box_nos"],
            "handover_page_no": handover["handover_page_no"],
        })
        result = {
            "ok": True,
            "message": (
                f"发运单 {shipment_id} 过磅交接 #{handover['id']} 已生效，"
                f"箱组 {'、'.join(handover['box_nos'])}"
            ),
            "handover": copy.deepcopy(handover),
            "auto_writeoffs": auto_writeoffs,
        }
        return self._record_request(request_id, result)

    def void_handover(self, handover_id: int, reason: str) -> dict[str, Any]:
        """作废唯一有效交接；作废后才允许重新过磅。"""
        handover = self._handovers.get(int(handover_id))
        if handover is None:
            raise ValueError(f"过磅交接 {handover_id} 不存在")
        if not handover.get("valid"):
            return copy.deepcopy(handover)
        handover["valid"] = False
        handover["voided"] = True
        handover["void_reason"] = reason
        handover["voided_at"] = _now()
        store.log_event("loading", handover_id, "void_handover", {"reason": reason})
        return copy.deepcopy(handover)

    def list_handovers(self, shipment_id: int | None = None) -> list[dict[str, Any]]:
        rows = list(self._handovers.values())
        if shipment_id is not None:
            rows = [h for h in rows if int(h["shipment_id"]) == int(shipment_id)]
        return [copy.deepcopy(h) for h in sorted(rows, key=lambda h: h["id"])]

    # ── 发运工作台查询 ──

    def shipment_workbench(self, shipment_id: int) -> dict[str, Any]:
        """发运工作台：实际装车页、核销记录、有效交接和旧页剩余箱。"""
        self._require_shipment(shipment_id)
        sheets = self.list_sheets(shipment_id)
        writeoffs = [
            copy.deepcopy(w) for w in self._writeoffs.values()
            if int(w["shipment_id"]) == int(shipment_id)
        ]
        submissions = [
            copy.deepcopy(s) for s in self._submissions.values()
            if int(s["shipment_id"]) == int(shipment_id)
        ]
        handovers = self.list_handovers(shipment_id)
        valid = next((h for h in handovers if h.get("valid")), None)
        pages = []
        for sheet in sheets:
            pages.append(self.page_status(sheet["page_no"]))
        return {
            "shipment_id": int(shipment_id),
            "sheets": sheets,
            "writeoffs": sorted(writeoffs, key=lambda w: w["id"]),
            "submissions": sorted(submissions, key=lambda s: s["id"]),
            "handovers": handovers,
            "valid_handover": valid,
            "final_box_nos": sorted({w["box_no"] for w in writeoffs}),
            "pages": pages,
        }

    def page_status(self, page_no: str) -> dict[str, Any]:
        """查旧页：已核销箱号/打印依据、剩余箱及何时可继续办理。"""
        sheet = self._require_sheet(page_no)
        latest = int(sheet["current_version"])
        current = self._sheet_snapshot(sheet, latest)

        all_boxes = [
            b for b in self._boxes.values() if b.get("page_no") == page_no
        ]
        shipped = []
        remaining = []
        for box in all_boxes:
            if box["status"] == BOX_WRITTEN:
                writeoff = self._writeoffs.get(int(box.get("writeoff_id") or 0))
                shipped.append({
                    "box_no": box["box_no"],
                    "status": box["status"],
                    "writeoff_id": box.get("writeoff_id"),
                    "打印依据": copy.deepcopy(writeoff.get("打印依据")) if writeoff else None,
                })
            elif box["status"] in ACTIVE_BOX_STATUS:
                remaining.append({
                    "box_no": box["box_no"],
                    "status": box["status"],
                    "scan_id": box.get("scan_id"),
                })

        pending = self._pending_reprint_for_page(page_no)
        reprints = self.list_reprints(page_no=page_no)
        completed = [r for r in reprints if r["status"] == REPRINT_DONE]
        can_continue_at = None
        can_continue = False
        if not pending:
            can_continue = True
            version_times = [
                v["created_at"] for v in sheet["versions"].values()
            ] if sheet.get("versions") else []
            can_continue_at = max(
                [r["completed_at"] for r in completed if r.get("completed_at")] +
                version_times +
                [sheet["created_at"]]
            )
        # 同一车已有有效交接时，旧页剩余箱需另行安排发运单
        if self._valid_handover_for_shipment(sheet.get("shipment_id")) is not None:
            can_continue = False
            can_continue_at = None

        return {
            "page_no": page_no,
            "shipment_id": sheet.get("shipment_id"),
            "status": sheet["status"],
            "current_version": latest,
            "handover_page_no": sheet.get("handover_page_no"),
            "shipped_boxes": shipped,
            "remaining_boxes": remaining,
            "pending_reprint": copy.deepcopy(pending),
            "reprints": reprints,
            "can_continue": can_continue,
            "can_continue_at": can_continue_at,
            "已核销箱号": [s["box_no"] for s in shipped],
            "剩余箱号": [b["box_no"] for b in remaining],
             "说明": self._page_continue_note(sheet, pending, remaining),
            "versions": current["versions_summary"],
        }

    def list_writeoffs(
        self,
        *,
        shipment_id: int | None = None,
        page_no: str | None = None,
        box_no: str | None = None,
    ) -> list[dict[str, Any]]:
        rows = list(self._writeoffs.values())
        if shipment_id is not None:
            rows = [w for w in rows if int(w["shipment_id"]) == int(shipment_id)]
        if page_no:
            rows = [w for w in rows if w["page_no"] == page_no]
        if box_no:
            rows = [w for w in rows if w["box_no"] == _box_key(box_no)]
        return [copy.deepcopy(w) for w in sorted(rows, key=lambda w: w["id"])]

    def list_submissions(self, shipment_id: int | None = None) -> list[dict[str, Any]]:
        rows = list(self._submissions.values())
        if shipment_id is not None:
            rows = [r for r in rows if int(r["shipment_id"]) == int(shipment_id)]
        return [copy.deepcopy(r) for r in sorted(rows, key=lambda r: r["id"])]

    def verify_shipment(self, shipment_id: int) -> dict[str, Any]:
        """核对首次提交是否办成、最终核销箱组与有效交接箱组是否一致。"""
        workbench = self.shipment_workbench(shipment_id)
        submissions = workbench["submissions"]
        first = submissions[0] if submissions else None
        valid = workbench["valid_handover"]
        final_nos = workbench["final_box_nos"]
        handover_nos = sorted(valid["box_nos"]) if valid else []
        return {
            "shipment_id": int(shipment_id),
            "first_submission_ok": bool(first),
            "first_submission": first,
            "first_submission_box_nos": first["box_nos"] if first else [],
            "final_box_nos": final_nos,
            "handover_box_nos": handover_nos,
            "handover_matches_final": bool(valid) and sorted(final_nos) == handover_nos,
            "handover_count": len(workbench["handovers"]),
            "valid_handover": valid,
            "writeoffs": workbench["writeoffs"],
        }

    # ── 内部辅助 ──

    def _select_boxes_for_new_sheet(
        self, packing_id: int, box_ids: list[int] | None, box_nos: list[str] | None,
    ) -> list[dict[str, Any]]:
        boxes = [
            b for b in self._boxes.values()
            if int(b["packing_id"]) == int(packing_id)
            and b["status"] == BOX_READY
            and not b.get("page_no")
        ]
        if box_ids is not None:
            wanted = {int(i) for i in box_ids}
            boxes = [b for b in boxes if b["id"] in wanted]
        if box_nos is not None:
            wanted_nos = {_box_key(n) for n in box_nos}
            boxes = [b for b in boxes if b["box_no"] in wanted_nos]
        return sorted(boxes, key=lambda b: (b["created_at"], b["id"]))

    def _boxes_for_page_download(self, sheet: dict[str, Any]) -> list[dict[str, Any]]:
        page_no = sheet["page_no"]
        result = []
        for box in self._boxes.values():
            if box.get("page_no") != page_no:
                continue
            if box["status"] not in ACTIVE_BOX_STATUS:
                continue
            # 已核销箱不重新出现在新版本；待补印/作废箱也不出现
            result.append(box)
        return sorted(result, key=lambda b: (b["created_at"], b["id"]))

    def _add_version(
        self,
        sheet: dict[str, Any],
        boxes: list[dict[str, Any]],
        operator: str,
        *,
        reason: str,
    ) -> dict[str, Any]:
        version_no = int(sheet["current_version"]) + 1
        print_time = _now()
        rows = []
        for index, box in enumerate(boxes, start=1):
            box["page_no"] = sheet["page_no"]
            box["sheet_version"] = version_no
            scan = self._find_any_valid_scan(sheet["page_no"], box["id"])
            rows.append({
                "row_no": index,
                "box_id": box["id"],
                "box_no": box["box_no"],
                "batch_no": box.get("batch_no", ""),
                "net_weight": box.get("net_weight"),
                "scan_status": "已扫码" if box["status"] == BOX_SCANNED and scan else "未扫码",
                "scan_id": scan["id"] if scan and box["status"] == BOX_SCANNED else None,
                "writeoff_status": "已核销" if box["status"] == BOX_WRITTEN else "未核销",
                "writeoff_id": box.get("writeoff_id"),
                "打印状态": "有效",
            })
        version = {
            "version": version_no,
            "created_at": print_time,
            "reason": reason,
            "operator": operator,
            "rows": rows,
            "status": SHEET_READY,
            "print_basis": {
                "页号": sheet["page_no"],
                "版本": version_no,
                "过磅交接页号": sheet["handover_page_no"],
                "打印时间": print_time,
                "打印箱组": [row["box_no"] for row in rows],
                "打印原因": reason,
            },
        }
        sheet["versions"][version_no] = version
        sheet["current_version"] = version_no
        return version

    def _sheet_snapshot(self, sheet: dict[str, Any], version: int | None = None) -> dict[str, Any]:
        selected_version = int(version) if version is not None else int(sheet["current_version"])
        version_data = sheet["versions"].get(selected_version)
        if version_data is None:
            raise ValueError(f"装车页 {sheet['page_no']} 不存在版本 {selected_version}")
        versions_summary = []
        for number in sorted(sheet["versions"]):
            data = sheet["versions"][number]
            versions_summary.append({
                "version": number,
                "created_at": data["created_at"],
                "reason": data["reason"],
                "status": data["status"],
                "box_nos": [row["box_no"] for row in data["rows"]],
                "打印依据": copy.deepcopy(data["print_basis"]),
            })
        rows = []
        for row in version_data["rows"]:
            row_copy = copy.deepcopy(row)
            box = self._boxes.get(int(row["box_id"]))
            row_copy["当前箱状态"] = box["status"] if box else "未知"
            row_copy["箱有效"] = bool(box and box["status"] in ACTIVE_BOX_STATUS)
            if box and box.get("reprint_of"):
                row_copy["补印来源箱号"] = self._boxes.get(int(box["reprint_of"]), {}).get("box_no")
            rows.append(row_copy)
        return {
            "page_no": sheet["page_no"],
            "packing_id": sheet["packing_id"],
            "shipment_id": sheet.get("shipment_id"),
            "handover_page_no": sheet.get("handover_page_no"),
            "status": sheet["status"],
            "current_version": int(sheet["current_version"]),
            "version": selected_version,
            "created_at": version_data["created_at"],
            "reason": version_data["reason"],
            "rows": rows,
            "row_count": len(rows),
            "print_basis": copy.deepcopy(version_data["print_basis"]),
            "versions_summary": versions_summary,
        }

    def _refresh_sheet_status(self, sheet: dict[str, Any]) -> None:
        pending = self._pending_reprint_for_page(sheet["page_no"])
        boxes = [
            b for b in self._boxes.values() if b.get("page_no") == sheet["page_no"]
            and b["status"] != BOX_VOID
        ]
        written = [b for b in boxes if b["status"] == BOX_WRITTEN]
        scanned = [b for b in boxes if b["status"] == BOX_SCANNED]
        active = [b for b in boxes if b["status"] in ACTIVE_BOX_STATUS]
        if pending:
            sheet["status"] = SHEET_MISPRINT
        elif active:
            sheet["status"] = SHEET_PARTIAL if written else (SHEET_LOADING if scanned else SHEET_READY)
        elif written:
            sheet["status"] = SHEET_DONE
        else:
            sheet["status"] = SHEET_READY
        version = sheet["versions"].get(int(sheet["current_version"]))
        if version is not None:
            version["status"] = sheet["status"]

    def _page_continue_note(
        self,
        sheet: dict[str, Any],
        pending: dict[str, Any] | None,
        remaining: list[dict[str, Any]],
    ) -> str:
        if pending:
            return (
                f"该页有错印箱 {pending['old_box_no']} 待补印，补印完成后方可继续办理"
                f"剩余箱{'、'.join(b['box_no'] for b in remaining) or '（无）'}"
            )
        if not remaining:
            return "该页已无可继续办理的剩余箱"
        handover = self._valid_handover_for_shipment(sheet.get("shipment_id"))
        if handover is not None:
            return (
                f"该车已有有效过磅交接 #{handover['id']}，剩余箱"
                f"{'、'.join(b['box_no'] for b in remaining)}需另排发运"
            )
        return f"该页当前可继续办理剩余箱{'、'.join(b['box_no'] for b in remaining)}"

    def _bind_sheet_shipment(self, sheet: dict[str, Any], shipment_id: int | None) -> None:
        if shipment_id is None:
            return
        self._require_shipment(shipment_id)
        current = sheet.get("shipment_id")
        if current is None:
            sheet["shipment_id"] = int(shipment_id)
        elif int(current) != int(shipment_id):
            raise ValueError(
                f"装车页 {sheet['page_no']} 已关联发运单 {current}，不能用于发运单 {shipment_id}"
            )

    def _require_shipment(self, shipment_id: int) -> dict[str, Any]:
        shipment = store.find("shipment", int(shipment_id))
        if shipment is None:
            raise ValueError(f"发运单 {shipment_id} 不存在")
        return shipment

    def _require_sheet(self, page_no: str) -> dict[str, Any]:
        sheet = self._sheets.get(str(page_no))
        if sheet is None:
            raise ValueError(f"装车页 {page_no} 不存在")
        return sheet

    def _box_by_no(self, box_no: str) -> dict[str, Any] | None:
        box_no = _box_key(box_no)
        for box in self._boxes.values():
            if box["box_no"] == box_no:
                return box
        return None

    def _find_row(self, version_data: dict[str, Any], box_id: int) -> dict[str, Any] | None:
        for row in version_data["rows"]:
            if int(row["box_id"]) == int(box_id):
                return row
        return None

    def _version_containing_box(
        self, sheet: dict[str, Any], box_id: int,
    ) -> dict[str, Any] | None:
        for number in sorted(sheet["versions"], reverse=True):
            version = sheet["versions"][number]
            if self._find_row(version, box_id) is not None:
                return version
        return None

    def _find_any_valid_scan(self, page_no: str, box_id: int) -> dict[str, Any] | None:
        scans = [
            s for s in self._scans.values()
            if s["page_no"] == page_no and int(s["box_id"]) == int(box_id) and s.get("valid")
        ]
        return scans[-1] if scans else None

    def _pending_reprint_for_box(self, box_id: int) -> dict[str, Any] | None:
        for reprint in self._reprints.values():
            if int(reprint["box_id"]) == int(box_id) and reprint["status"] == REPRINT_PENDING:
                return reprint
        return None

    def _pending_reprint_for_page(self, page_no: str) -> dict[str, Any] | None:
        for reprint in self._reprints.values():
            if reprint["page_no"] == page_no and reprint["status"] == REPRINT_PENDING:
                return reprint
        return None

    def _valid_handover_for_shipment(self, shipment_id: int | None) -> dict[str, Any] | None:
        if shipment_id is None:
            return None
        for handover in self._handovers.values():
            if int(handover["shipment_id"]) == int(shipment_id) and handover.get("valid"):
                return handover
        return None

    def _check_request(self, request_id: str) -> dict[str, Any] | None:
        if not request_id:
            return None
        cached = self._idempotency.get(request_id)
        return copy.deepcopy(cached) if cached is not None else None

    def _record_request(self, request_id: str, result: dict[str, Any]) -> dict[str, Any]:
        if request_id:
            self._idempotency[request_id] = copy.deepcopy(result)
        return result

    @staticmethod
    def _to_float(value: float | str | None) -> float | None:
        if value is None or value == "":
            return None
        try:
            return float(str(value).replace("kg", "").strip())
        except (TypeError, ValueError):
            return None


loading_service = LoadingService()
